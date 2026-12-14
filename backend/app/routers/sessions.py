"""Saved sign-ins API. Cookies never leave the backend."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response

from app.config import get_settings
from app.identity import attach_user_cookie, resolve_user_id
from app.models.schemas import (
    BrowserSessionListResponse,
    BrowserSessionRecord,
    SessionImportRequest,
    SessionLoginRequest,
    SessionReimportRequest,
)
from app.services import browser_sessions as sessions
from app.storage.database import MonitorStore

router = APIRouter()


def _store(request: Request) -> MonitorStore:
    return request.app.state.store


def _http_error(exc: sessions.SessionError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail={"error": exc.code, "message": exc.message, "status_code": None},
    )


def _not_found(session_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "not_found",
            "message": f"Saved sign-in {session_id} was not found.",
            "status_code": None,
        },
    )


def _owned(store: MonitorStore, session_id: str, user_id: str) -> dict:
    session = store.get_browser_session(session_id)
    if session is None or session["user_id"] != user_id:
        raise _not_found(session_id)
    return session


def _record(store: MonitorStore, session: dict | None) -> BrowserSessionRecord:
    if session is None:
        raise HTTPException(status_code=404, detail="Saved sign-in was removed.")
    return BrowserSessionRecord.model_validate(sessions.public_session(store, session))


def _require_window() -> None:
    if not get_settings().enable_interactive_login:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "interactive_login_disabled",
                "message": (
                    "Opening a sign-in window is turned off on this server. "
                    "Import a cookies file exported from your own browser instead."
                ),
                "status_code": None,
            },
        )


def _label(label: str, url: str) -> str:
    cleaned = " ".join((label or "").split())
    if cleaned:
        return cleaned[:80]
    return sessions.site_origin(url).split("://", 1)[1]


@router.get("/api/sessions", response_model=BrowserSessionListResponse)
def list_sessions(request: Request, response: Response) -> BrowserSessionListResponse:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    return BrowserSessionListResponse(
        sessions=[_record(store, item) for item in store.list_browser_sessions(user_id)],
        interactive_login=get_settings().enable_interactive_login,
    )


@router.post("/api/sessions/login", response_model=BrowserSessionRecord)
def start_login(body: SessionLoginRequest, request: Request, response: Response) -> BrowserSessionRecord:
    """Open a visible browser window so the person can sign in themselves."""
    _require_window()
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    try:
        origin = sessions.site_origin(body.url)
        session = store.create_browser_session(
            user_id=user_id,
            label=_label(body.label, body.url),
            site_origin=origin,
            start_url=body.url.strip(),
            status=sessions.CAPTURING,
        )
        sessions.start_capture(store, session["id"], body.url.strip())
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    return _record(store, store.get_browser_session(session["id"]))


@router.post("/api/sessions/{session_id}/relogin", response_model=BrowserSessionRecord)
def relogin(session_id: str, request: Request, response: Response) -> BrowserSessionRecord:
    """Open the window again, starting from the saved cookies, to renew the sign-in."""
    _require_window()
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    session = _owned(store, session_id, user_id)
    try:
        initial = sessions.decrypt_state(session["state_blob"])
    except Exception:
        initial = None
    try:
        sessions.start_capture(store, session_id, session["start_url"], initial_state=initial)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    return _record(store, store.get_browser_session(session_id))


@router.post("/api/sessions/{session_id}/done", response_model=BrowserSessionRecord)
def finish_login(session_id: str, request: Request, response: Response) -> BrowserSessionRecord:
    """The person has signed in: close the window and keep the session."""
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    _owned(store, session_id, user_id)
    return _record(store, sessions.finish_capture(store, session_id))


@router.post("/api/sessions/import", response_model=BrowserSessionRecord)
def import_cookies(body: SessionImportRequest, request: Request, response: Response) -> BrowserSessionRecord:
    """Create a saved sign-in from a cookies file exported from the person's own browser."""
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    try:
        origin = sessions.site_origin(body.url)
        state = sessions.parse_cookie_file(body.content, body.url)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    session = store.create_browser_session(
        user_id=user_id,
        label=_label(body.label, body.url),
        site_origin=origin,
        start_url=body.url.strip(),
        status=sessions.VERIFYING,
        state_blob=sessions.encrypt_state(state),
    )
    # Not trusted until Sentinel has opened the page with these cookies.
    sessions.start_verification(store, session["id"])
    return _record(store, store.get_browser_session(session["id"]))


@router.post("/api/sessions/{session_id}/verify", response_model=BrowserSessionRecord)
def verify_sign_in(session_id: str, request: Request, response: Response) -> BrowserSessionRecord:
    """Check again that a saved sign-in works, without signing in again."""
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    _owned(store, session_id, user_id)
    try:
        sessions.start_verification(store, session_id)
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    return _record(store, store.get_browser_session(session_id))


@router.post("/api/sessions/{session_id}/import", response_model=BrowserSessionRecord)
def reimport_cookies(
    session_id: str,
    body: SessionReimportRequest,
    request: Request,
    response: Response,
) -> BrowserSessionRecord:
    """Replace a saved sign-in's cookies with a fresh export."""
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    session = _owned(store, session_id, user_id)
    try:
        state = sessions.parse_cookie_file(body.content, session["start_url"])
    except sessions.SessionError as exc:
        raise _http_error(exc) from exc
    store.update_browser_session(
        session_id,
        state_blob=sessions.encrypt_state(state),
        status=sessions.VERIFYING,
        message=None,
        last_refreshed_at=datetime.now(timezone.utc),
        expired_at=None,
    )
    sessions.start_verification(store, session_id)
    return _record(store, store.get_browser_session(session_id))


@router.delete("/api/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, request: Request, response: Response) -> None:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    _owned(store, session_id, user_id)
    in_use = store.monitors_using_session(session_id)
    if in_use:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "in_use",
                "message": (
                    f"{len(in_use)} monitor(s) use this sign-in. Delete them or switch "
                    "them to another sign-in first."
                ),
                "status_code": None,
            },
        )
    sessions.cancel_capture(session_id)
    store.delete_browser_session(session_id)
