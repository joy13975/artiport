import io
import json
import os
import socket
import subprocess
import sys
import time
import zipfile

import httpx

from artiport.auth import Auth
from artiport.config import Settings
from artiport.store import Store


def test_noninteractive_initialization_keeps_secrets_private_and_cannot_reset_password(tmp_path):
    command = [sys.executable, "-m", "artiport.cli", "admin", "init", "--password-stdin"]
    env = {**os.environ, "ARTIPORT_DATA": str(tmp_path)}
    original, replacement = "original-private-recovery-password", "replacement-private-password"
    initialized = subprocess.run(
        command, env=env, input=original + "\n", capture_output=True, text=True, timeout=5
    )
    assert initialized.returncode == 0, initialized.stderr
    rejected = subprocess.run(
        command, env=env, input=replacement + "\n", capture_output=True, text=True, timeout=5
    )
    assert rejected.returncode != 0
    for result in (initialized, rejected):
        assert original not in result.stdout + result.stderr
        assert replacement not in result.stdout + result.stderr
    auth = Auth(Store(Settings(tmp_path)))
    assert auth.password(original, "local-test")


def test_task_sessions_publish_revise_and_copy_without_exposing_credentials(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = f"http://localhost:{listener.getsockname()[1]}"
        config = tmp_path / "client.json"
        config.write_text(
            json.dumps(
                {
                    "url": origin,
                    "token_command": [sys.executable, "-m", "artiport.cli", "admin", "token"],
                }
            )
        )
        env = {
            **os.environ,
            "ARTIPORT_CONFIG": str(config),
            "ARTIPORT_DATA": str(tmp_path),
            "ARTIPORT_ORIGIN": origin,
            "ARTIPORT_CONTENT_ORIGIN": origin.replace("localhost", "127.0.0.1"),
        }
        env.pop("ARTIPORT_TOKEN", None)
        with (tmp_path / "server.log").open("w") as log:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "artiport.server:create_app",
                    "--factory",
                    "--fd",
                    str(listener.fileno()),
                ],
                env=env,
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
                    raise RuntimeError((tmp_path / "server.log").read_text())

                def run(session, *args, succeeds=True):
                    result = subprocess.run(
                        [sys.executable, "-m", "artiport.cli", "--session", str(session), *args],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    assert (result.returncode == 0) == succeeds, result.stderr
                    return json.loads(result.stdout if succeeds else result.stderr)

                first, second = tmp_path / "first.json", tmp_path / "second.json"
                valid_config = config.read_text()
                invalid_config = json.loads(valid_config)
                invalid_config["url"] = origin + "/wrong-base"
                config.write_text(json.dumps(invalid_config))
                assert "error" in run(first, "connect", "--name", "report", succeeds=False)
                assert not first.exists()
                config.write_text(valid_config)
                identity = run(first, "connect", "--name", "report")
                other = run(second, "connect", "--name", "report")
                assert identity["owner"] != other["owner"]
                assert "token" not in identity
                assert first.stat().st_mode & 0o777 == 0o600
                assert "error" in run(first, "connect", "--name", "report", succeeds=False)
                unsafe_directory = tmp_path / "unsafe-dist"
                unsafe_directory.mkdir()
                (unsafe_directory / "index.html").write_text("<h1>Private session nearby</h1>")
                unsafe_session = unsafe_directory / "task.json"
                run(unsafe_session, "connect", "--name", "unsafe-location")
                assert "error" in run(
                    unsafe_session,
                    "publish",
                    str(unsafe_directory),
                    "--title",
                    "Unsafe package",
                    succeeds=False,
                )
                directory = tmp_path / "dist"
                directory.mkdir()
                html = directory / "index.html"
                html.write_text("<h1>First report</h1>")
                item = run(first, "publish", str(directory), "--title", "Thread report")
                assert item["owner"] == identity["owner"]
                assert run(first, "inspect", item["id"])["url"] == item["url"]
                assert "error" in run(
                    second,
                    "publish",
                    str(directory),
                    "--title",
                    "Forbidden",
                    "--artifact",
                    item["id"],
                    "--expected",
                    "1",
                    succeeds=False,
                )
                html.write_text("<h1>Revised report</h1>")
                revised = run(
                    first,
                    "publish",
                    str(directory),
                    "--title",
                    "Revised report",
                    "--artifact",
                    item["id"],
                    "--expected",
                    "1",
                )
                assert revised["latest"] == 2
                check = tmp_path / "check.py"
                check.write_text(
                    "import json, pathlib, sys\n"
                    "page = pathlib.Path(sys.argv[1], 'index.html').read_text()\n"
                    "project = json.load(sys.stdin)['project']\n"
                    "sys.exit('Not reviewed' if project == 'held' and 'ok' not in page else 0)\n"
                )
                configured = json.loads(valid_config)
                revision = ("--artifact", item["id"], "--expected", "2", "--project", "held")
                publish = ("publish", str(directory), "--title", "Checked report")

                def configure(command):
                    config.write_text(json.dumps(configured | {"check_command": command}))

                configure([sys.executable, str(check)])
                for args in (("--project", "held"), revision):
                    assert run(first, *publish, *args, succeeds=False)["error"] == "Not reviewed"
                assert run(first, "inspect", item["id"])["latest"] == 2
                assert run(first, *publish)["latest"] == 1
                html.write_text("<h1>Revised report</h1>ok")
                assert run(first, *publish, *revision)["latest"] == 3
                silent = [sys.executable, "-c", "raise SystemExit(3)"]
                for broken in ([str(tmp_path / "gone")], silent, "check.py", []):
                    configure(broken)
                    assert "check_command" in run(first, *publish, succeeds=False)["error"]
                config.write_text(valid_config)
                for reference in (item["id"] + "@1@typo", item["id"] + "@0", item["id"] + "@"):
                    assert "error" in run(second, "copy", reference, succeeds=False)
                    rejected_output = tmp_path / "rejected.zip"
                    assert "error" in run(
                        second,
                        "download",
                        reference,
                        "--output",
                        str(rejected_output),
                        succeeds=False,
                    )
                    assert not rejected_output.exists()
                copied = run(second, "copy", item["id"] + "@1", "--title", "My report")
                assert copied["owner"] == other["owner"]
                assert copied["parent_id"] == item["id"]
                output = tmp_path / "copy.zip"
                run(second, "download", copied["id"], "--output", str(output))
                with zipfile.ZipFile(io.BytesIO(output.read_bytes())) as archive:
                    assert archive.read("index.html") == b"<h1>First report</h1>"
                for command in ("archive", "delete"):
                    arguments = [command, item["id"], *(["--yes"] if command == "delete" else [])]
                    assert "error" in run(second, *arguments, succeeds=False)
                assert run(first, "archive", item["id"])["state"] == "archived"
                assert "error" in run(
                    first,
                    "download",
                    item["id"],
                    "--output",
                    str(tmp_path / "archived.zip"),
                    succeeds=False,
                )
                assert run(first, "revive", item["id"])["url"] == item["url"]
                restored = tmp_path / "restored.zip"
                run(first, "download", item["id"], "--output", str(restored))
                with zipfile.ZipFile(restored) as archive:
                    assert archive.read("index.html") == html.read_bytes()
                unconfirmed = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "artiport.cli",
                        "--session",
                        str(first),
                        "delete",
                        item["id"],
                    ],
                    env=env,
                    capture_output=True,
                    timeout=5,
                )
                assert unconfirmed.returncode != 0
                assert run(first, "inspect", item["id"])["state"] == "active"
                assert run(first, "delete", item["id"], "--yes")["state"] == "deleted"
                assert "error" in run(first, "revive", item["id"], succeeds=False)
                assert run(second, "inspect", copied["id"])["state"] == "active"
                first.chmod(0o644)
                assert "error" in run(first, "list", succeeds=False)
            finally:
                server.terminate()
                server.wait(timeout=5)


def test_browse_signs_in_with_the_keychain_key_without_printing_it(tmp_path):
    keychain = tmp_path / "keychain"
    fake = tmp_path / "bin" / "security"
    fake.parent.mkdir()
    fake.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, shlex, sys\n"
        f"store = pathlib.Path({str(keychain)!r})\n"
        "if sys.argv[1:] == ['-i']:\n"
        "    words = shlex.split(sys.stdin.read())\n"
        "    store.write_text(words[words.index('-w') + 1])\n"
        "elif store.exists():\n"
        "    print(store.read_text())\n"
        "else:\n"
        "    sys.exit(44)\n"
    )
    fake.chmod(0o755)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = f"http://localhost:{listener.getsockname()[1]}"
        env = {
            **os.environ,
            "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}",
            "ARTIPORT_DATA": str(tmp_path),
            "ARTIPORT_ORIGIN": origin,
            "ARTIPORT_CONTENT_ORIGIN": origin.replace("localhost", "127.0.0.1"),
        }

        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "artiport.cli", "--url", origin, *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        missing = cli("browse")
        assert missing.returncode != 0
        created = cli("key", "create")
        assert created.returncode == 0, created.stderr
        public = json.loads(created.stdout)["public_key"]
        assert json.loads(cli("key", "create").stdout)["public_key"] == public
        assert cli("admin", "key", "add", public, "--name", "test").returncode == 0
        with (tmp_path / "server.log").open("w") as log:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "artiport.server:create_app",
                    "--factory",
                    "--fd",
                    str(listener.fileno()),
                ],
                env=env,
                pass_fds=(listener.fileno(),),
                stdout=log,
                stderr=log,
            )
        try:
            for _ in range(200):
                try:
                    if httpx.get(origin + "/health", timeout=0.1).status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.02)
            browsed = cli("browse")
            assert browsed.returncode == 0, browsed.stderr
            with httpx.Client(base_url=origin) as browser:
                assert browser.get(json.loads(browsed.stdout)["url"]).status_code == 303
                assert browser.get("/api/artifacts").status_code == 200
            private = keychain.read_text().strip()
            for result in (created, browsed):
                assert private not in result.stdout + result.stderr
        finally:
            server.terminate()
            server.wait(timeout=5)
