"""Run the REAL kiosk app under a REAL uvicorn server, for end-to-end transport tests.

The server gets exactly the options ``python -m app`` would use (``uvicorn_options``),
except that it listens on 127.0.0.1 and a free port, so tests never touch the network.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn

from app.__main__ import uvicorn_options
from app.config import Settings
from app.main import create_app
from app.schedule.store import ScheduleStore


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def running_kiosk(settings: Settings, store: ScheduleStore | None = None) -> Iterator[int]:
    """Yield the port of a live kiosk on 127.0.0.1 (HTTPS if settings say so)."""
    port = free_port()
    options = uvicorn_options(settings, no_reload=True)
    options.update(host="127.0.0.1", port=port, factory=False)
    server = uvicorn.Server(uvicorn.Config(create_app(settings, schedule_store=store), **options))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("test kiosk did not start")
        time.sleep(0.05)
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(10)
