from __future__ import annotations


class WebpageToolError(Exception):
    """A page fetch failed before any goal decision."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)

    def to_dict(self) -> dict[str, object]:
        return {
            "error": self.code,
            "message": self.message,
            "status_code": self.status_code,
        }


_BLOCKING_CODES = frozenset(
    {
        "access_denied",
        "authentication_required",
        "captcha_required",
        "login_required",
        "otp_required",
        "paywall",
    }
)


def is_blocking_error_code(code: str | None) -> bool:
    return (code or "") in _BLOCKING_CODES
