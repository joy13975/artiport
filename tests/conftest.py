import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from artiport.auth import Auth
from artiport.config import Settings
from artiport.store import Store

PORTAL_PASSWORD = "temporary-portal-password"


@pytest.fixture(scope="session")
def renderer(tmp_path_factory):
    root = tmp_path_factory.mktemp("renderer")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        with (root / "server.log").open("w") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "artiport.export:renderer_app",
                    "--factory",
                    "--fd",
                    str(listener.fileno()),
                ],
                env={**os.environ, "ARTIPORT_DATA": str(root)},
                pass_fds=(listener.fileno(),),
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(100):
                    try:
                        if httpx.get(origin + "/health", timeout=0.1).status_code == 200:
                            break
                    except httpx.TransportError:
                        time.sleep(0.02)
                else:
                    raise RuntimeError((root / "server.log").read_text())
                yield origin
            finally:
                process.terminate()
                process.wait(timeout=5)


@pytest.fixture
def portal(tmp_path):
    """A running portal with its store; content is served from the other loopback name."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        settings = Settings(
            tmp_path / "data", f"http://localhost:{port}", f"http://127.0.0.1:{port}"
        )
        store = Store(settings)
        Auth(store).initialize(PORTAL_PASSWORD)
        env = {
            **os.environ,
            "ARTIPORT_DATA": str(settings.data),
            "ARTIPORT_ORIGIN": settings.origin,
            "ARTIPORT_CONTENT_ORIGIN": settings.content_origin,
        }
        command = [sys.executable, "-m", "uvicorn", "artiport.server:create_app", "--factory"]
        with (tmp_path / "portal.log").open("w") as log:
            process = subprocess.Popen(
                [*command, "--timeout-graceful-shutdown", "1", "--fd", str(listener.fileno())],
                env=env,
                pass_fds=(listener.fileno(),),
                stdout=log,
                stderr=log,
            )
            try:
                httpx.get(settings.origin + "/health", timeout=10).raise_for_status()
                yield store
            finally:
                process.terminate()
                process.wait(timeout=10)
