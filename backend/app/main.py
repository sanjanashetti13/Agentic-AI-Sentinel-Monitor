from contextlib import asynccontextmanager
import hmac
import asyncio
import logging

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import cors_origin_list, get_settings
from app.identity import attach_user_cookie, resolve_user_id
from app.security import install as install_security, warn_about_defaults
from app.models.schemas import (
    AlertListResponse,
    AlertRecord,
    AlertStatus,
    AlertUpdate,
    GmailMatchedEmail,
    HealthResponse,
    MonitorCheckResponse,
    MonitorCreate,
    MonitorDetailResponse,
    MonitorListResponse,
    MonitorRecord,
    MonitorUpdate,
    SchedulerMonitorListResponse,
    SchedulerMonitorRecord,
    NotificationResult,
    ObservationRecord,
    SystemStatusResponse,
)
from app.routers.gmail import router as gmail_router
from app.routers.sessions import router as sessions_router
from app.services.gmail import start_mailbox_sync, stop_mailbox_sync
from app.services.monitoring import (
    MonitoringCheckError,
    create_monitor_record,
    due_website_monitors,
    note_scheduler_poll,
    run_monitor_check,
    system_status,
)
from app.services.notifications import notify_alert
from app.storage.database import MonitorStore
from app.tools.web_monitor import WebpageToolError

logger = logging.getLogger("sentinel.website_monitor")


@asynccontextmanager
async def lifespan(app: FastAPI):
    sentinel = logging.getLogger("sentinel")
    sentinel.setLevel(logging.INFO)
    if not sentinel.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        sentinel.addHandler(handler)
    settings = get_settings()
    warn_about_defaults()
    store = MonitorStore(settings.database_path)
    store.initialize()
    from app.services.own_browser import sweep_orphans

    removed = await asyncio.to_thread(sweep_orphans)
    if removed:
        sentinel.info("[Sessions] Closed %d sign-in window(s) left open by a restart.", removed)
    app.state.store = store
    start_mailbox_sync(store)
    try:
        yield
    finally:
        stop_mailbox_sync()


app = FastAPI(
    title="Sentinel",
    description="Autonomous personal digital monitoring agent",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def unhandled_api_error(request: Request, exc: Exception) -> JSONResponse:
    """Return JSON so the browser still receives CORS headers."""
    logger.exception("Unhandled API error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "error": "internal",
                "message": "The Sentinel API could not complete this request.",
            }
        },
    )

# Security layer first, so CORS wraps it and its refusals reach the browser.
install_security(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origin_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(gmail_router)
app.include_router(sessions_router)


def _store(request: Request) -> MonitorStore:
    return request.app.state.store


def _monitor_record(item: dict) -> MonitorRecord:
    return MonitorRecord.model_validate(item)


def _not_found(monitor_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "not_found",
            "message": f"Monitor {monitor_id} was not found.",
            "status_code": None,
        },
    )


def _alert_not_found(alert_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "not_found",
            "message": f"Alert {alert_id} was not found.",
            "status_code": None,
        },
    )


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="sentinel")


@app.get("/api/status", response_model=SystemStatusResponse)
def get_status(request: Request) -> SystemStatusResponse:
    return system_status(_store(request))


@app.post("/api/monitors", response_model=MonitorRecord)
def create_monitor(body: MonitorCreate, request: Request, response: Response) -> MonitorRecord:
    user_id = resolve_user_id(request)
    session_id = (body.session_id or "").strip() or None
    if session_id is not None:
        _require_owned_session(_store(request), session_id, user_id)
    try:
        created = create_monitor_record(
            _store(request),
            body.goal,
            body.url,
            user_id=user_id,
            kind=body.kind,
            check_interval_seconds=body.check_interval_seconds,
            session_id=session_id if body.kind == "website" else None,
        )
    except WebpageToolError as exc:
        raise HTTPException(status_code=422, detail=exc.to_dict()) from exc
    attach_user_cookie(response, user_id, request=request)
    return _monitor_record(created)


@app.get("/api/monitors", response_model=MonitorListResponse)
def list_monitors(request: Request, response: Response) -> MonitorListResponse:
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    records = [
        _monitor_record(item)
        for item in _store(request).list_monitors()
        if str(item.get("user_id") or "") == user_id
    ]
    return MonitorListResponse(monitors=records)


@app.get(
    "/api/internal/scheduler/monitors",
    response_model=SchedulerMonitorListResponse,
)
def list_scheduler_monitors(request: Request) -> SchedulerMonitorListResponse:
    """Website monitors that are due now. Browser sessions cannot call this.

    n8n ticks every 10 seconds; each monitor's own interval decides whether
    it is returned on a given tick.
    """
    if not _scheduler_authorized(request):
        raise HTTPException(status_code=404, detail="Not found.")
    note_scheduler_poll()
    records = [
        SchedulerMonitorRecord(
            id=str(item["id"]),
            enabled=bool(item.get("enabled", True)),
            kind=item.get("kind") or "website",
        )
        for item in due_website_monitors(_store(request))
    ]
    return SchedulerMonitorListResponse(monitors=records)


@app.get("/api/monitors/{monitor_id}", response_model=MonitorDetailResponse)
def get_monitor(monitor_id: str, request: Request, response: Response) -> MonitorDetailResponse:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    monitor = _owned_monitor(store, monitor_id, user_id)
    if monitor is None:
        raise _not_found(monitor_id)
    latest = store.get_latest_observation(monitor_id)
    observations = store.list_observations(monitor_id)
    payload = dict(monitor)
    payload["latest_observation"] = (
        ObservationRecord.model_validate(latest) if latest else None
    )
    payload["observations"] = [
        ObservationRecord.model_validate(item) for item in observations
    ]
    if monitor.get("kind") == "gmail":
        payload["matched_emails"] = [
            GmailMatchedEmail.model_validate(item)
            for item in store.list_gmail_matches(monitor_id)
        ]
        connection = store.get_gmail_connection(user_id)
        payload["last_email_received_at"] = (
            connection.get("last_email_received_at") if connection else None
        )
    return MonitorDetailResponse.model_validate(payload)


@app.patch("/api/monitors/{monitor_id}", response_model=MonitorRecord)
def update_monitor(
    monitor_id: str,
    body: MonitorUpdate,
    request: Request,
    response: Response,
) -> MonitorRecord:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    if _owned_monitor(store, monitor_id, user_id) is None:
        raise _not_found(monitor_id)
    updated = None
    if body.session_id is not None:
        new_session = body.session_id.strip() or None
        if new_session is not None:
            _require_owned_session(store, new_session, user_id)
        updated = store.set_monitor_session(monitor_id, new_session)
    if body.enabled is not None:
        updated = store.set_enabled(monitor_id, body.enabled)
    if body.check_interval_seconds is not None:
        updated = store.set_check_interval(monitor_id, body.check_interval_seconds)
    if updated is None:
        raise _not_found(monitor_id)
    return _monitor_record(updated)


@app.delete("/api/monitors/{monitor_id}", status_code=204)
def delete_monitor(monitor_id: str, request: Request, response: Response) -> None:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    if _owned_monitor(store, monitor_id, user_id) is None:
        raise _not_found(monitor_id)
    deleted = store.delete_monitor(monitor_id)
    if not deleted:
        raise _not_found(monitor_id)


@app.post("/api/monitors/{monitor_id}/check", response_model=MonitorCheckResponse)
def check_monitor(monitor_id: str, request: Request, response: Response) -> MonitorCheckResponse:
    store = _store(request)
    if _scheduler_authorized(request):
        if store.get_monitor(monitor_id) is None:
            raise _not_found(monitor_id)
        logger.info("[N8N] Scheduled check accepted monitor_id=%s", monitor_id)
    else:
        user_id = resolve_user_id(request)
        attach_user_cookie(response, user_id, request=request)
        if _owned_monitor(store, monitor_id, user_id) is None:
            raise _not_found(monitor_id)
    try:
        return run_monitor_check(store, monitor_id)
    except KeyError:
        raise _not_found(monitor_id) from None
    except MonitoringCheckError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_dict(),
        ) from exc


def _scheduler_authorized(request: Request) -> bool:
    expected = get_settings().scheduler_token.strip()
    provided = request.headers.get("x-sentinel-scheduler", "").strip()
    if not expected or not provided or len(expected) != len(provided):
        return False
    return hmac.compare_digest(expected, provided)


def _require_owned_session(store: MonitorStore, session_id: str, user_id: str) -> dict:
    session = store.get_browser_session(session_id)
    if session is None or session["user_id"] != user_id:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "unknown_session",
                "message": "That saved sign-in does not exist. Add it on the Integrations page first.",
                "status_code": None,
            },
        )
    return session


def _owned_monitor(store: MonitorStore, monitor_id: str, user_id: str) -> dict | None:
    monitor = store.get_monitor(monitor_id)
    if monitor is None or str(monitor.get("user_id") or "") != user_id:
        return None
    return monitor


def _owned_alert(store: MonitorStore, alert_id: str, user_id: str) -> dict | None:
    alert = store.get_alert(alert_id)
    if alert is None:
        return None
    if _owned_monitor(store, str(alert["monitor_id"]), user_id) is None:
        return None
    return alert


def _alert_record(item: dict) -> AlertRecord:
    return AlertRecord.model_validate(item)


@app.get("/api/alerts", response_model=AlertListResponse)
def list_alerts(
    request: Request,
    response: Response,
    status: AlertStatus | None = None,
) -> AlertListResponse:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    owned_ids = {
        str(item["id"])
        for item in store.list_monitors()
        if str(item.get("user_id") or "") == user_id
    }
    records = [
        _alert_record(item)
        for item in store.list_alerts(status=status)
        if str(item.get("monitor_id") or "") in owned_ids
    ]
    return AlertListResponse(alerts=records)


@app.get("/api/alerts/{alert_id}", response_model=AlertRecord)
def get_alert(alert_id: str, request: Request, response: Response) -> AlertRecord:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    alert = _owned_alert(store, alert_id, user_id)
    if alert is None:
        raise _alert_not_found(alert_id)
    return _alert_record(alert)


@app.patch("/api/alerts/{alert_id}", response_model=AlertRecord)
def update_alert(
    alert_id: str,
    body: AlertUpdate,
    request: Request,
    response: Response,
) -> AlertRecord:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    if _owned_alert(store, alert_id, user_id) is None:
        raise _alert_not_found(alert_id)
    updated = store.set_alert_status(alert_id, body.status)
    if updated is None:
        raise _alert_not_found(alert_id)
    return _alert_record(updated)


@app.post("/api/alerts/{alert_id}/notify", response_model=NotificationResult)
def send_alert_notification(
    alert_id: str,
    request: Request,
    response: Response,
) -> NotificationResult:
    store = _store(request)
    user_id = resolve_user_id(request)
    attach_user_cookie(response, user_id, request=request)
    if _owned_alert(store, alert_id, user_id) is None:
        raise _alert_not_found(alert_id)
    return notify_alert(store, alert_id)
