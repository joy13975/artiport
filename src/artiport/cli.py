import argparse
import getpass
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

import httpx
import uvicorn

from artiport import relay, viewer_key
from artiport.auth import Auth
from artiport.config import Settings, validate_origin
from artiport.store import SCOPES, Problem, Store


def pack(directory):
    directory = directory.resolve(strict=True)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Symlinks are not allowed in published packages: {path}")
            if path.is_file():
                relative = path.relative_to(directory)
                if any(part.startswith(".") for part in relative.parts):
                    raise ValueError(
                        f"Hidden files must be removed from the publish directory: {path}"
                    )
                archive.write(path, relative.as_posix())
    return output.getvalue()


def client_config():
    path = Path(os.environ.get("ARTIPORT_CONFIG", "~/.config/artiport/client.json")).expanduser()
    return json.loads(path.read_text())


def operator_command(config, name):
    command = config[name]
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) for part in command)
    ):
        raise ValueError(f"client.json {name} must be a nonempty argument array")
    return command


def viewer_url(args):
    if args.session:
        url = json.loads(args.session.read_text())["url"]
    else:
        url = args.url or os.environ.get("ARTIPORT_URL") or client_config()["url"]
    url = url.rstrip("/")
    validate_origin(url)
    return url


def reply_address():
    """The calling agent's own address, if the operator configured how to ask for it."""
    try:
        command = client_config().get("address_command")
    except FileNotFoundError:
        return None
    if not command:
        return None
    asked = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if asked.returncode:
        print(asked.stderr.strip(), file=sys.stderr)
        return None
    return asked.stdout.strip()


def check(directory, metadata):
    """Let the operator's check_command, if there is one, refuse a package before its upload."""
    try:
        config = client_config()
    except FileNotFoundError:
        return
    if "check_command" not in config:
        return
    command = operator_command(config, "check_command")
    try:
        checked = subprocess.run(
            [*command, directory.resolve()],
            input=json.dumps(metadata),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Nothing was published: check_command did not run: {error}") from error
    if checked.returncode:
        raise ValueError(
            checked.stderr.strip()
            or f"Nothing was published: check_command exited {checked.returncode} and said nothing"
        )


def save_attachments(client, artifact, number, folder):
    response = client.get(f"/api/artifacts/{artifact}/answers")
    response.raise_for_status()
    sent = [item for item in response.json()["items"] if item["number"] == number]
    if not sent:
        raise ValueError(f"Artifact {artifact} has no answers #{number}")
    folder = folder or Path(tempfile.gettempdir()) / "artiport" / artifact / str(number)
    saved = []
    for answer in sent[0]["answers"]:
        for file in answer["files"]:
            download = client.get(f"/api/artifacts/{artifact}/attachments/{file['id']}")
            download.raise_for_status()
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{file['id'][:8]}-{file['name']}"
            path.write_bytes(download.content)
            saved.append({"question": answer["id"], **file, "path": str(path.resolve())})
    return {"files": saved}


def browse(url, artifact):
    key = viewer_key.load(url)
    if key is None:
        raise ValueError(f"No viewer key for {url}; run artiport key create and enroll it")
    with httpx.Client(base_url=url, timeout=30) as client:
        challenge = client.post(viewer_key.CHALLENGE_PATH)
        challenge.raise_for_status()
        challenge = challenge.json()
        response = client.post(
            viewer_key.VERIFY_PATH,
            json={
                "challenge_id": challenge["challenge_id"],
                "public_key": viewer_key.public_hex(key),
                "signature": key.sign(viewer_key.message(url, challenge["challenge"])).hex(),
                "artifact": artifact,
            },
        )
        response.raise_for_status()
        return response.json()


def parser():
    root = argparse.ArgumentParser(
        description="Artiport: publish static artifacts from any harness"
    )
    connection = root.add_mutually_exclusive_group()
    connection.add_argument("--url")
    connection.add_argument("--session", type=Path, help="Private credentials for this task")
    sub = root.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("setup", help="Install and verify a local Compose deployment")
    setup.add_argument("--directory", type=Path, default=Path.cwd())
    setup.add_argument(
        "--skill-dir",
        type=Path,
        action="append",
        help="Harness skills directory; repeat for more harnesses (default: ~/.agents/skills)",
    )
    connect = sub.add_parser(
        "connect", help="Create a new task session using operator configuration"
    )
    connect.add_argument("--name", required=True, help="Short task label; a unique suffix is added")
    connect.add_argument("--scope", choices=SCOPES, default="write")
    sub.add_parser("relay", help="Deliver answers with the operator's deliver_command, forever")
    key = sub.add_parser("key", help="Manage this machine's viewer key in macOS Keychain")
    key.add_subparsers(dest="action", required=True).add_parser(
        "create", help="Create the key if missing and print its public half"
    )
    view = sub.add_parser("browse", help="Print a one-time link that signs a browser in read-only")
    view.add_argument("artifact", nargs="?", help="ID, optionally followed by @revision")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    renderer = sub.add_parser("renderer")
    renderer.add_argument("--host", default="127.0.0.1")
    renderer.add_argument("--port", type=int, default=8767)
    admin = sub.add_parser("admin")
    commands = admin.add_subparsers(dest="action", required=True)
    initialize = commands.add_parser("init")
    password = initialize.add_mutually_exclusive_group()
    password.add_argument("--password-file", type=Path)
    password.add_argument("--password-stdin", action="store_true")
    token = commands.add_parser("token")
    token.add_argument("owner")
    token.add_argument("--scope", choices=SCOPES, default="write")
    commands.add_parser("gc")
    keys = commands.add_parser("key").add_subparsers(dest="key_action", required=True)
    add = keys.add_parser("add")
    add.add_argument("public_key")
    add.add_argument("--name", required=True)
    keys.add_parser("remove").add_argument("public_key")
    keys.add_parser("list")
    listing = sub.add_parser("list")
    listing.add_argument("--query", default="")
    listing.add_argument("--state", choices=["active", "dormant", "archived"])
    listing.add_argument("--offset", type=int, default=0)
    listing.add_argument("--limit", type=int, default=100)
    for name in ("inspect", "answers", "lineage", "revive", "archive", "delete"):
        command = sub.add_parser(name)
        command.add_argument("artifact")
        if name == "delete":
            command.add_argument(
                "--yes",
                action="store_true",
                required=True,
                help="Confirm permanent deletion of all revisions",
            )
    attachments = sub.add_parser(
        "attachments", help="Save the files attached to one message of answers"
    )
    attachments.add_argument("artifact")
    attachments.add_argument("number", type=int, help="The answers' number, as in their message")
    attachments.add_argument("--to", type=Path, help="Folder (default: a temporary folder)")
    publish = sub.add_parser("publish")
    publish.add_argument("directory", type=Path)
    publish.add_argument("--title", required=True)
    publish.add_argument("--description", default="")
    publish.add_argument("--project", default="")
    publish.add_argument("--entry", default="index.html")
    publish.add_argument("--artifact")
    publish.add_argument("--expected", type=int)
    publish.add_argument(
        "--reply-to", help="Session that receives the answers to this package's questions"
    )
    publish.add_argument("--request-id", default=None, help="Reuse this ID when retrying a publish")
    copy = sub.add_parser("copy")
    copy.add_argument("artifact", help="source ID, optionally followed by @revision")
    copy.add_argument("--title")
    download = sub.add_parser("download")
    download.add_argument("artifact")
    download.add_argument("--output", type=Path, required=True)
    return root


def main():
    args = parser().parse_args()
    try:
        if args.command == "setup":
            from artiport.setup import install

            result = install(args.directory, args.skill_dir or [Path("~/.agents/skills")])
            print(json.dumps(result))
            return
        if args.command == "connect":
            if not args.session:
                raise ValueError("connect requires --session PATH before the command")
            if args.session.exists():
                raise ValueError("Session already exists; reuse it without running connect again")
            config = client_config()
            url = config["url"]
            validate_origin(url)
            owner = f"{args.name}-{uuid.uuid4().hex}"
            command = operator_command(config, "token_command")
            scope = [] if args.scope == "write" else ["--scope", args.scope]
            issued = subprocess.run(
                [*command, owner, *scope], capture_output=True, text=True, timeout=30
            )
            if issued.returncode:
                raise ValueError(f"Task token issuer failed ({issued.returncode}): {issued.stderr}")
            credentials = json.loads(issued.stdout)
            if credentials.get("owner") != owner or credentials.get("scope") != args.scope:
                raise ValueError("Token issuer did not return the requested task owner and scope")
            if not credentials.get("token"):
                raise ValueError("Task token issuer returned no token")
            credentials["url"] = url
            args.session.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with open(
                args.session, "x", opener=lambda path, flags: os.open(path, flags, 0o600)
            ) as out:
                json.dump(credentials, out)
            print(json.dumps({"session": str(args.session), "owner": owner, "url": url}))
            return
        if args.command == "key":
            url = viewer_url(args)
            public_key = viewer_key.public_hex(viewer_key.create(url))
            print(json.dumps({"url": url, "public_key": public_key}))
            return
        if args.command == "browse":
            print(json.dumps(browse(viewer_url(args), args.artifact)))
            return
        if args.command in {"serve", "renderer"}:
            if args.command == "serve":
                from artiport.server import create_app
            else:
                from artiport.export import renderer_app as create_app

            uvicorn.run(
                create_app(),
                host=args.host,
                port=args.port,
                proxy_headers=True,
                forwarded_allow_ips="*",
                timeout_graceful_shutdown=5,
            )
            return
        if args.command == "admin":
            store = Store(Settings.environment())
            if args.action == "init":
                if args.password_file:
                    if stat.S_IMODE(args.password_file.stat().st_mode) & 0o077:
                        raise ValueError("Password file must not be accessible to group or others")
                    password = args.password_file.read_text().strip()
                elif args.password_stdin:
                    password = sys.stdin.read().strip()
                else:
                    password = getpass.getpass("Recovery password (16+ characters): ")
                    if password != getpass.getpass("Confirm: "):
                        raise ValueError("Passwords did not match")
                Auth(store).initialize(password)
                result = {"initialized": True}
            elif args.action == "key":
                auth = Auth(store)
                if args.key_action == "add":
                    auth.add_key(args.public_key, args.name)
                elif args.key_action == "remove":
                    auth.remove_key(args.public_key)
                result = {"keys": auth.keys()}
            elif args.action == "token":
                result = {
                    "owner": args.owner,
                    "scope": args.scope,
                    "token": store.token(args.owner, args.scope),
                }
            else:
                result = {"changes": store.gc()}
            print(json.dumps(result))
            return
        if args.session:
            if stat.S_IMODE(args.session.stat().st_mode) & 0o077:
                raise ValueError("Session file must not be accessible to group or others")
            credentials = json.loads(args.session.read_text())
            token, url = credentials["token"], credentials["url"]
        else:
            token = os.environ.get("ARTIPORT_TOKEN")
            url = args.url or os.environ.get("ARTIPORT_URL", "http://localhost:8765")
        if not token:
            raise ValueError("Set ARTIPORT_TOKEN to your task token. See the server's /llms.txt")
        with httpx.Client(
            base_url=url.rstrip("/"), timeout=120, headers={"Authorization": f"Bearer {token}"}
        ) as client:
            if args.command == "relay":
                command = client_config().get("deliver_command")
                if not command:
                    raise ValueError("Set deliver_command in client.json before running the relay")
                relay.run(client, command)
            if args.command == "attachments":
                saved = save_attachments(client, args.artifact, args.number, args.to)
                print(json.dumps(saved, ensure_ascii=False))
                return
            if args.command == "publish":
                if args.session and args.session.resolve().is_relative_to(args.directory.resolve()):
                    raise ValueError("Keep the task session outside the published directory")
                params = {
                    key: getattr(args, key)
                    for key in ("title", "description", "project", "entry", "expected")
                    if getattr(args, key) is not None
                }
                if reply_to := args.reply_to or reply_address():
                    params["reply_to"] = reply_to
                if args.artifact:
                    params["artifact_id"] = args.artifact
                    if args.expected is None:
                        raise ValueError("Updating requires --expected from artiport inspect")
                check(args.directory, params)
                response = client.post(
                    "/api/artifacts",
                    params=params,
                    content=pack(args.directory),
                    headers={
                        "Content-Type": "application/zip",
                        "Idempotency-Key": args.request_id or uuid.uuid4().hex,
                    },
                )
            elif args.command == "list":
                response = client.get(
                    "/api/artifacts",
                    params={
                        "q": args.query,
                        "offset": args.offset,
                        "limit": args.limit,
                        **({"state": args.state} if args.state else {}),
                    },
                )
            else:
                parts = args.artifact.split("@")
                if len(parts) > 2 or not parts[0]:
                    raise ValueError("Use an artifact ID, optionally followed by @REVISION")
                artifact_id = parts[0]
                revision = None
                if len(parts) == 2:
                    if (
                        args.command not in {"copy", "download"}
                        or not parts[1].isascii()
                        or not parts[1].isdigit()
                        or int(parts[1]) < 1
                    ):
                        raise ValueError("Only copy/download accept @REVISION, a positive integer")
                    revision = int(parts[1])
                path = f"/api/artifacts/{artifact_id}"
                if args.command == "copy":
                    response = client.post(
                        path + "/copy",
                        json={
                            "revision": revision,
                            "title": args.title,
                        },
                    )
                elif args.command in {"revive", "archive"}:
                    response = client.post(path + "/" + args.command)
                elif args.command == "delete":
                    response = client.delete(path)
                elif args.command in {"lineage", "answers"}:
                    response = client.get(path + "/" + args.command)
                elif args.command == "download":
                    response = client.get(
                        path + "/download",
                        params={**({"revision": revision} if revision is not None else {})},
                    )
                else:
                    response = client.get(path)
            response.raise_for_status()
            if args.command == "download":
                with args.output.open("xb") as output:
                    output.write(response.content)
                print(json.dumps({"output": str(args.output)}))
            else:
                print(json.dumps(response.json(), ensure_ascii=False))
    except (
        Problem,
        ValueError,
        OSError,
        httpx.HTTPError,
        subprocess.SubprocessError,
        KeyError,
    ) as error:
        if isinstance(error, httpx.HTTPStatusError):
            message = error.response.text
        else:
            message = str(error)
        print(json.dumps({"error": message}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
