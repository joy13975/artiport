import os
import socket
import subprocess
import sys
import time

import httpx
import pytest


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
