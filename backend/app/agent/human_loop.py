"""Deterministic stops for CAPTCHA, OTP, login, and paywalls."""

from __future__ import annotations

from app.models.schemas import ActionDecision
from app.tools.page_extract import (
    challenge_in_text,
    login_wall_in_text,
    otp_in_text,
    paywall_in_text,
)

_BLOCKS: dict[str, tuple[str, str]] = {
    "captcha_required": (
        "blocked_requires_user",
        "A CAPTCHA is present. Sentinel will not solve it.",
    ),
    "otp_required": (
        "blocked_requires_user",
        "An OTP is required. Sentinel will not enter it.",
    ),
    "login_required": (
        "blocked_requires_user",
        "Login is required. Sentinel will not sign in.",
    ),
    "authentication_required": (
        "blocked_requires_user",
        "Authentication is required. Sentinel will not sign in.",
    ),
    "access_denied": (
        "blocked_requires_user",
        "The site refused Sentinel. Sentinel will not work around it.",
    ),
    "paywall": (
        "blocked_requires_user",
        "This page is behind a paywall. Sentinel will not bypass it.",
    ),
}


def detect_human_loop_block(
    *,
    page_text: str | None = None,
    error_code: str | None = None,
) -> tuple[str, str] | None:
    """Same wall rules as the page tool, applied to already-extracted text.

    A long page that only mentions a CAPTCHA, a "Sign in" link, or a
    password field elsewhere is ordinary content, not a wall.
    """
    if error_code and error_code in _BLOCKS:
        return _BLOCKS[error_code]
    text = page_text or ""
    if challenge_in_text(text):
        return _BLOCKS["captcha_required"]
    if otp_in_text(text):
        return _BLOCKS["otp_required"]
    if paywall_in_text(text):
        return _BLOCKS["paywall"]
    if login_wall_in_text(text):
        return _BLOCKS["login_required"]
    return None


def apply_human_loop_safety(
    decision: ActionDecision,
    *,
    page_text: str | None = None,
    error_code: str | None = None,
) -> ActionDecision:
    blocked = detect_human_loop_block(page_text=page_text, error_code=error_code)
    if blocked is None:
        return decision
    state, message = blocked
    return decision.model_copy(
        update={
            "action_type": "request_approval",
            "human_loop_state": state,
            "requires_approval": True,
            "reason": message,
            "user_notification": message,
            "summary": message,
        }
    )
