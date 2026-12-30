import io
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import httpx

from artiport.config import Settings


def run(command, *, input=None):
    result = subprocess.run(command, input=input, capture_output=True, text=True, timeout=900)
    if result.returncode:
        raise ValueError(f"Setup failed: {shlex.join(command)}\n{result.stderr}")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    return result.stdout


def install(directory, skill_dirs):
    directory = directory.expanduser().resolve(strict=True)
    if not all(
        (directory / name).is_file()
        for name in ("compose.yaml", "pyproject.toml", "skill/SKILL.md")
    ):
        raise ValueError("Run setup from the Artiport checkout or pass --directory PATH")
    docker, uv = shutil.which("docker"), shutil.which("uv")
    if not docker or not uv:
        raise ValueError(
            "Install Docker with Compose and uv, start the Docker engine, then rerun setup"
        )
    selector = (
        ["--context", os.environ["DOCKER_CONTEXT"]]
        if os.environ.get("DOCKER_CONTEXT")
        else ["--host", os.environ["DOCKER_HOST"]]
        if os.environ.get("DOCKER_HOST")
        else ["--context", run([docker, "context", "show"]).strip()]
    )
    engine = [docker, *selector]
    if run([*engine, "info", "--format", "{{.OSType}}"]).strip() != "linux":
        raise ValueError(
            "Artiport requires a Linux Docker engine (including Docker Desktop or Colima)"
        )
    compose = [
        *engine,
        "compose",
        "--project-directory",
        str(directory),
        "--file",
        str(directory / "compose.yaml"),
    ]
    rendered = json.loads(run([*compose, "config", "--format", "json"]))
    compose += ["--project-name", rendered["name"]]
    environment = rendered["services"]["artiport"]["environment"]
    origin, content = environment["ARTIPORT_ORIGIN"], environment["ARTIPORT_CONTENT_ORIGIN"]
    Settings(data=directory / ".artiport", origin=origin, content_origin=content)
    config = (
        Path(os.environ.get("ARTIPORT_CONFIG", "~/.config/artiport/client.json"))
        .expanduser()
        .resolve()
    )
    issuer = [*compose, "exec", "-T", "artiport", "/app/.venv/bin/artiport", "admin", "token"]
    expected = {"url": origin, "token_command": issuer}
    if config.exists() and not expected.items() <= json.loads(config.read_text()).items():
        raise ValueError(
            f"Existing client configuration differs: {config}. "
            "Choose ARTIPORT_CONFIG or update it explicitly"
        )
    target = directory / "skill"
    links = [path.expanduser().absolute() / "artiport" for path in skill_dirs]
    for link in links:
        if (link.exists() or link.is_symlink()) and (
            not link.is_symlink() or link.resolve() != target
        ):
            raise ValueError(f"Skill destination already belongs to another installation: {link}")

    print("Building Artiport and waiting for both services to be healthy...", file=sys.stderr)
    run([*compose, "up", "-d", "--build", "--wait", "--wait-timeout", "120", "artiport"])
    private = directory / ".artiport" / "setup"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    recovery = private / "recovery-password"
    with httpx.Client(base_url=origin, timeout=15) as client:
        response = client.get("/api/auth/status")
        response.raise_for_status()
        if not response.json()["initialized"]:
            if not recovery.exists():
                with open(
                    recovery, "x", opener=lambda path, flags: os.open(path, flags, 0o600)
                ) as out:
                    out.write(secrets.token_urlsafe(32) + "\n")
            if recovery.stat().st_mode & 0o077:
                raise ValueError(f"Recovery password file must be private: {recovery}")
            run(
                [
                    *compose,
                    "exec",
                    "-T",
                    "artiport",
                    "/app/.venv/bin/artiport",
                    "admin",
                    "init",
                    "--password-stdin",
                ],
                input=recovery.read_text(),
            )
        response = client.get("/health")
        response.raise_for_status()
        if not response.json()["ok"]:
            raise ValueError("Artiport lifecycle worker is unhealthy")
        response = client.get(content + "/v/setup-check/index.html")
        if response.status_code != 401:
            raise ValueError(
                f"Content origin is not reachable as Artiport: {content} ({response.status_code})"
            )

    run([uv, "tool", "install", "--editable", str(directory)])
    cli = Path(run([uv, "tool", "dir", "--bin"]).strip()) / "artiport"
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(config, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
            json.dump(expected, out, indent=2)
    for link in links:
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(target, target_is_directory=True)

    session = private / "task.json"
    prefix = [str(cli), "--session", str(session)]
    if not session.exists():
        run([*prefix, "connect", "--name", "setup-check"])
    package = private / "report"
    package.mkdir(exist_ok=True)
    html = b"<!doctype html><title>Artiport setup check</title><h1>Publishing works</h1>"
    (package / "index.html").write_bytes(html)
    published = json.loads(run([*prefix, "publish", str(package), "--title", "Setup check"]))
    artifact = published["id"]
    archive = private / f"{artifact}.zip"
    run([*prefix, "archive", artifact])
    run([*prefix, "revive", artifact])
    run([*prefix, "download", artifact, "--output", str(archive)])
    with zipfile.ZipFile(io.BytesIO(archive.read_bytes())) as downloaded:
        if downloaded.read("index.html") != html:
            raise ValueError(f"Setup read-back differs from published bytes: {artifact}")
    run([*prefix, "delete", artifact, "--yes"])
    archive.unlink()
    return {
        "url": origin,
        "cli": str(cli),
        "config": str(config),
        "skills": [str(link) for link in links],
        "recovery_password_file": str(recovery) if recovery.exists() else None,
        "verified": ["publish", "archive", "revive", "download", "delete"],
        "next": (
            "Open the portal, choose Can't use a passkey?, sign in with your recovery "
            "password, and register a passkey in Settings. Agents must not enroll passkeys."
        ),
    }
