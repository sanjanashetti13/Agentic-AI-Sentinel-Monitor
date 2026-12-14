"""Sign-in window in the person's own installed Chrome or Edge.

Playwright's bundled Chromium announces that it is automated, and Google (and
some other sites) refuse to complete a sign-in there: the sign-in page closes
and the person lands back on the signed-out page. This driver starts the
browser that is already installed on the computer, exactly as a person would,
with a throw-away profile, and only *reads* its cookies and local storage
afterwards. Sentinel clicks nothing, types nothing, and changes nothing about
how the browser presents itself. The person signs in.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger("sentinel.sessions")

SNAPSHOT_INTERVAL_SECONDS = 0.5
CONNECT_TIMEOUT_SECONDS = 20.0

_CANDIDATES: dict[str, tuple[str, ...]] = {
    "chrome": (
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
    ),
    "edge": (
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/microsoft-edge",
        "/usr/bin/microsoft-edge-stable",
    ),
}


def find_browser(preference: str = "auto") -> tuple[str, str] | None:
    """Return (name, executable) for an installed Chrome or Edge, else None.

    ``preference`` is "auto", "chrome", "edge", or "chromium" (use Playwright's
    bundled browser, so nothing is returned here).
    """
    wanted = preference.strip().lower()
    if wanted == "chromium":
        return None
    names = [wanted] if wanted in _CANDIDATES else list(_CANDIDATES)
    for name in names:
        for template in _CANDIDATES[name]:
            path = Path(os.path.expandvars(template))
            if path.is_file():
                return name, str(path)
    return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        if os.name == "nt":
            # Chrome starts helper processes; end the whole tree.
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def _remove_profile(path: str) -> None:
    for _ in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)
    logger.warning("[Sessions] Could not remove the temporary sign-in profile.")


def _snapshot(context) -> dict[str, Any]:
    """Cookies and local storage of the open pages, without opening any tab.

    Playwright's own storage_state() opens a temporary about:blank tab per
    origin when attached to a normal browser, which flickers tabs open and
    shut in front of the person. Reading cookies and evaluating in pages that
    are already open does not.
    """
    from playwright.sync_api import Error as PlaywrightError

    origins: dict[str, list[dict[str, str]]] = {}
    for page in list(context.pages):
        url = page.url
        if not url.startswith(("http://", "https://")):
            continue
        try:
            items = page.evaluate(
                "() => Object.entries(localStorage).map(([name, value]) => ({name, value}))"
            )
        except PlaywrightError:
            continue  # Mid-navigation or blocked storage; the next snapshot retries.
        if items:
            parts = url.split("/", 3)
            origins["/".join(parts[:3])] = items
    return {
        "cookies": context.cookies(),
        "origins": [{"origin": o, "localStorage": v} for o, v in origins.items()],
    }


def own_browser_driver(
    executable: str,
    url: str,
    initial_state: dict[str, Any] | None,
    stop: threading.Event,
    publish: Callable[[dict[str, Any]], None],
    deadline: float,
) -> str:
    """Open the installed browser on ``url`` and wait while the person signs in."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    from app.services.browser_sessions import state_is_empty

    profile = tempfile.mkdtemp(prefix="sentinel-signin-")
    port = _free_port()
    proc = subprocess.Popen(
        [
            executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    started = time.monotonic()
    try:
        with sync_playwright() as playwright:
            browser = None
            connect_by = time.monotonic() + CONNECT_TIMEOUT_SECONDS
            while browser is None:
                if proc.poll() is not None:
                    raise RuntimeError("BrowserExitedEarly")
                try:
                    browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                except PlaywrightError:
                    if time.monotonic() > connect_by:
                        raise RuntimeError("BrowserDidNotStart") from None
                    time.sleep(0.4)
            context = browser.contexts[0]
            if initial_state and not state_is_empty(initial_state):
                try:
                    context.add_cookies(initial_state.get("cookies") or [])
                except PlaywrightError:
                    pass  # Old cookies are a convenience; signing in again still works.
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except PlaywrightError:
                pass
            outcome = "done"
            while True:
                if stop.is_set():
                    outcome = "done"
                    break
                if time.monotonic() >= deadline:
                    outcome = "timeout"
                    break
                if proc.poll() is not None or not browser.is_connected():
                    outcome = "closed"
                    break
                try:
                    publish(_snapshot(context))
                except PlaywrightError:
                    outcome = "closed"
                    break
                stop.wait(SNAPSHOT_INTERVAL_SECONDS)
            try:
                publish(_snapshot(context))
            except PlaywrightError:
                pass
            logger.info(
                "[Sessions] Sign-in window (own browser) ended: %s after %.0fs",
                outcome,
                time.monotonic() - started,
            )
            return outcome
    finally:
        _stop_process(proc)
        _remove_profile(profile)


def sweep_orphans() -> int:
    """Close sign-in browsers left behind by a backend that was stopped or reloaded.

    A window opened for a sign-in belongs to the backend run that opened it. If
    the backend restarts, nothing is left to read it, so it is closed and its
    temporary profile removed. Returns how many profile folders were removed.
    """
    root = Path(tempfile.gettempdir())
    leftovers = [p for p in root.glob("sentinel-signin-*") if p.is_dir()]
    if not leftovers:
        return 0
    for folder in leftovers:
        try:
            if os.name == "nt":
                script = (
                    "Get-CimInstance Win32_Process | Where-Object "
                    "{ $_.CommandLine -like '*--user-data-dir=" + str(folder) + "*' } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                )
                subprocess.run(["powershell", "-NoProfile", "-Command", script],
                               capture_output=True, check=False, timeout=20)
            else:
                subprocess.run(["pkill", "-f", f"--user-data-dir={folder}"], capture_output=True, check=False, timeout=20)
        except (OSError, subprocess.SubprocessError):
            continue
    time.sleep(1)
    for folder in leftovers:
        _remove_profile(str(folder))
    return len(leftovers)
