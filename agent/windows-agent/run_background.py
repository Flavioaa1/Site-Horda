"""Windowless background runner for Site Horda Windows Agent.

Designed to be launched by Windows Task Scheduler via pythonw.exe.
Redirects stdout/stderr to a rotating log file before importing uvicorn,
loads .env configuration, waits for the configured network interface if
needed (e.g. Tailscale initializing after Windows logon), and starts uvicorn.
"""

from __future__ import annotations

import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

MAX_LOG_BYTES = 5 * 1024 * 1024  # 5 MB
LOG_FILENAME = "horda-windows-agent.log"
OLD_LOG_FILENAME = "horda-windows-agent.log.old"


def _timestamp() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _configure_logging() -> Path:
    log_dir = Path(os.getenv("HORDA_AGENT_LOG_DIR", r"D:\Android\Cache\logs"))
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / LOG_FILENAME
    old_log_path = log_dir / OLD_LOG_FILENAME

    if log_path.exists():
        try:
            if log_path.stat().st_size > MAX_LOG_BYTES:
                if old_log_path.exists():
                    old_log_path.unlink()
                log_path.replace(old_log_path)
        except OSError:
            pass

    log_stream = open(log_path, mode="a", encoding="utf-8", buffering=1)
    sys.stdout = log_stream
    sys.stderr = log_stream
    return log_path


def _host_is_present(target_host: str) -> bool:
    import psutil

    for addrs in psutil.net_if_addrs().values():
        for addr in addrs:
            if addr.address == target_host:
                return True
    return False


def _wait_for_host(target_host: str) -> None:
    if target_host in {"127.0.0.1", "0.0.0.0", "::", "::1"}:
        return

    waited_seconds = 0
    while not _host_is_present(target_host):
        if waited_seconds == 0 or waited_seconds % 60 == 0:
            print(
                f"[{_timestamp()}] Waiting for configured bind address to become active "
                f"(waited {waited_seconds}s)...",
                flush=True,
            )
        time.sleep(3)
        waited_seconds += 3


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    os.chdir(script_dir)
    script_dir_str = str(script_dir)
    if script_dir_str not in sys.path:
        sys.path.insert(0, script_dir_str)

    from dotenv import load_dotenv

    env_path = script_dir / ".env"
    load_dotenv(env_path)

    log_path = _configure_logging()
    print(f"[{_timestamp()}] Starting Site Horda Windows Agent runner (log: {log_path})", flush=True)

    try:
        host = os.getenv("AGENT_HOST", "127.0.0.1").strip()
        port_raw = os.getenv("AGENT_PORT", "9000").strip()
        port = int(port_raw)
        token = os.getenv("AGENT_BEARER_TOKEN", "").strip()

        if len(token) < 24 or "CHANGE_ME" in token:
            print(
                f"[{_timestamp()}] ERROR: AGENT_BEARER_TOKEN is missing or too short (< 24 chars).",
                flush=True,
            )
            return 1

        _wait_for_host(host)

        import uvicorn

        print(f"[{_timestamp()}] Launching uvicorn on port {port}...", flush=True)
        uvicorn.run(
            "app.main:app",
            host=host,
            port=port,
            server_header=False,
            use_colors=False,
            log_level="info",
        )
        return 0
    except Exception:
        print(f"[{_timestamp()}] FATAL: Unhandled exception in runner:", flush=True)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
