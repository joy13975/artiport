import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from importlib.resources import files
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from artiport.answers import MAX_FILES, MAX_TEXT, Answers
from artiport.auth import VIEWER_SECONDS, Auth, digest
from artiport.config import CONTENT_SANDBOX, Settings, content_headers
from artiport.content import content_type, navigation_offset
from artiport.store import VIEW_SUFFIX, Problem, Store
from artiport.viewer_key import CHALLENGE_PATH, VERIFY_PATH

LOGGER = logging.getLogger("artiport")
ARTIFACT_REF = r"^[a-f0-9]{32}(@[1-9][0-9]{0,8})?$"


class Login(BaseModel):
    password: str = Field(max_length=1024)


class Credential(BaseModel):
    challenge_id: str = Field(max_length=128)
    credential: dict
    name: str = Field(default="Passkey", max_length=100)


class KeyLogin(BaseModel):
    challenge_id: str = Field(max_length=128)
    public_key: str = Field(max_length=64)
    signature: str = Field(max_length=128)
    artifact: str | None = Field(default=None, pattern=ARTIFACT_REF)


class TokenInput(BaseModel):
    owner: str = Field(min_length=1, max_length=160)
    scope: str = "write"


class CopyInput(BaseModel):
    revision: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=200)


class PinInput(BaseModel):
    pinned: bool


class AttachedFile(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Answer(BaseModel):
    id: str
    question: str
    choices: list[str]
    notes: str
    fields: dict[str, list[str]]
    files: list[AttachedFile] = Field(max_length=MAX_FILES)


class AnswersInput(BaseModel):
    revision: int = Field(ge=1)
    expected: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    answers: list[Answer] = Field(min_length=1)


class DeliveryInput(BaseModel):
    error: str | None = Field(max_length=500)


def create_app(settings=None, clock=None):
    settings = settings or Settings.environment()
    store = Store(settings, **({"clock": clock} if clock else {}))
    auth = Auth(store)
    answers = Answers(store)
    navigation = files("artiport").joinpath("web/content.js").read_bytes()
    with store.transaction() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS views (token TEXT PRIMARY KEY, artifact_id TEXT, "
            "revision INTEGER, session_hash TEXT, expires REAL)"
        )

    async def collector():
        while True:
            await run_in_threadpool(store.gc)
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(collector())

        def failed(finished):
            if not finished.cancelled() and finished.exception():
                app.state.lifecycle_error = str(finished.exception())
                LOGGER.error("Lifecycle worker failed", exc_info=finished.exception())

        task.add_done_callback(failed)
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Artiport", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store, app.state.auth, app.state.lifecycle_error = store, auth, None
    app.state.answered = asyncio.Event()
    pdf_lock = asyncio.Lock()

    @app.exception_handler(Problem)
    async def problem(request, error):
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}}, status_code=error.status
        )

    @app.middleware("http")
    async def boundaries(request, call_next):
        origin = str(request.base_url).rstrip("/")
        if (
            origin not in {settings.origin, settings.content_origin}
            and request.url.path != "/health"
        ):
            return JSONResponse({"error": {"message": "Unknown Artiport host"}}, status_code=400)
        if origin == settings.content_origin and not request.url.path.startswith("/v/"):
            return Response(status_code=404)
        if origin == settings.origin and request.url.path.startswith("/v/"):
            return Response(status_code=404)
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and not request.headers.get("authorization", "").startswith("Bearer ")
            and request.headers.get("origin") != settings.origin
            # The CLI calls these without a browser; the signature is the credential.
            and request.url.path not in {CHALLENGE_PATH, VERIFY_PATH}
        ):
            return JSONResponse({"error": {"message": "Request origin rejected"}}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if origin == settings.origin:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                f"frame-src {settings.content_origin}; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        return response

    def identity(request: Request):
        header = request.headers.get("authorization", "")
        if header.startswith("Bearer "):
            return store.identity(header.removeprefix("Bearer "))
        return signed_in(request)

    def signed_in(request: Request):
        """A human session, or else an agent's read-only viewer session."""
        try:
            return auth.session(request.cookies.get(auth.cookie))
        except Problem:
            if auth.viewer_cookie not in request.cookies:
                raise
            return auth.viewer(request.cookies[auth.viewer_cookie])

    def browser(request: Request):
        return auth.session(request.cookies.get(auth.cookie))

    def writer(who=Depends(identity)):
        if who["scope"] not in {"write", "admin"}:
            raise Problem(
                403, "READ_ONLY", "This token is read-only; it cannot renew or change artifacts"
            )
        return who

    def relay(who=Depends(identity)):
        if who["scope"] != "relay":
            raise Problem(403, "RELAY_ONLY", "Only the operator's relay can deliver answers")

    def set_session(response, token, cookie=auth.cookie, seconds=settings.session_seconds):
        response.set_cookie(
            cookie,
            token,
            httponly=True,
            samesite="strict",
            secure=settings.origin.startswith("https:"),
            max_age=seconds,
        )
        return response

    @app.get("/health")
    def health():
        return JSONResponse(
            {"ok": app.state.lifecycle_error is None, "lifecycle_error": app.state.lifecycle_error},
            status_code=503 if app.state.lifecycle_error else 200,
        )

    @app.get("/api/auth/status")
    def status(request: Request):
        with store.transaction() as db:
            initialized = bool(db.execute("SELECT 1 FROM settings WHERE key='password'").fetchone())
            passkeys = db.execute("SELECT count(*) FROM passkeys").fetchone()[0]
        try:
            who = signed_in(request)
        except Problem as error:
            if error.status != 401:
                raise
            who = None
        return {
            "initialized": initialized,
            "authenticated": who is not None,
            "readonly": who is not None and who["scope"] == "read",
            "passkeys": passkeys,
        }

    @app.post("/api/auth/password")
    def password(data: Login, request: Request):
        token = auth.password(data.password, request.client.host)
        return set_session(JSONResponse({"ok": True}), token)

    @app.post("/api/auth/logout")
    def logout(request: Request, who=Depends(signed_in)):
        response = JSONResponse({"ok": True})
        if who["scope"] == "admin":
            auth.logout(request.cookies[auth.cookie])
            response.delete_cookie(auth.cookie)
        else:
            auth.logout_viewer(request.cookies[auth.viewer_cookie])
            response.delete_cookie(auth.viewer_cookie)
        return response

    @app.post(CHALLENGE_PATH)
    def key_challenge():
        return auth.key_challenge()

    @app.post(VERIFY_PATH)
    def key_verify(data: KeyLogin):
        ticket = auth.key_ticket(data.challenge_id, data.public_key, data.signature)
        url = f"{settings.origin}/api/auth/key/enter?ticket={ticket}"
        if data.artifact:
            url += f"&artifact={quote(data.artifact)}"
        return {"url": url}

    @app.get("/api/auth/key/enter")
    def key_enter(
        ticket: str = Query(max_length=128),
        artifact: str | None = Query(None, pattern=ARTIFACT_REF),
    ):
        target = "/"
        if artifact:
            artifact_id, _, revision = artifact.partition("@")
            target = f"/a/{artifact_id}" + (f"/r/{revision}" if revision else "") + VIEW_SUFFIX
        return set_session(
            RedirectResponse(target, status_code=303),
            auth.redeem(ticket),
            auth.viewer_cookie,
            VIEWER_SECONDS,
        )

    @app.post("/api/auth/passkey/options")
    def passkey_options():
        return auth.options("login")

    @app.post("/api/auth/passkey/verify")
    def passkey_verify(data: Credential):
        token = auth.verify("login", data.challenge_id, data.credential)
        return set_session(JSONResponse({"ok": True}), token)

    @app.post("/api/auth/passkey/register/options")
    def register_options(who=Depends(browser)):
        return auth.options("register", who["session"])

    @app.post("/api/auth/passkey/register/verify")
    def register_verify(data: Credential, who=Depends(browser)):
        auth.verify("register", data.challenge_id, data.credential, who["session"], data.name)
        return {"ok": True}

    @app.post("/api/tokens")
    def token(data: TokenInput, who=Depends(browser)):
        return {
            "token": store.token(data.owner, data.scope),
            "owner": data.owner,
            "scope": data.scope,
        }

    @app.get("/api/artifacts")
    def listing(
        q: str = "",
        state: str | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
        who=Depends(identity),
    ):
        return store.listing(q, state, offset, limit)

    @app.post("/api/artifacts")
    async def publish(
        request: Request,
        title: str,
        description: str = "",
        project: str = "",
        entry: str = "index.html",
        artifact_id: str | None = None,
        expected: int | None = Query(None, ge=1),
        reply_to: str | None = None,
        who=Depends(writer),
    ):
        package = bytearray()
        async for chunk in request.stream():
            package.extend(chunk)
            if len(package) > settings.max_upload:
                raise Problem(413, "PACKAGE_TOO_LARGE", "Compressed package exceeds upload limit")
        return await run_in_threadpool(
            store.publish,
            who["owner"],
            bytes(package),
            title,
            description,
            project,
            entry,
            artifact_id,
            expected,
            request.headers.get("idempotency-key"),
            reply_to,
        )

    @app.get("/api/artifacts/{artifact_id}")
    def describe(artifact_id: str, who=Depends(identity)):
        return store.describe(artifact_id)

    @app.get("/api/artifacts/{artifact_id}/answers")
    def answers_listing(artifact_id: str, who=Depends(identity)):
        return answers.listing(artifact_id)

    @app.post("/api/artifacts/{artifact_id}/answers")
    async def submit(artifact_id: str, data: AnswersInput, who=Depends(browser)):
        items = [item.model_dump() for item in data.answers]
        result = await run_in_threadpool(
            answers.submit, artifact_id, data.revision, data.expected, data.text, items
        )
        arrived, app.state.answered = app.state.answered, asyncio.Event()
        arrived.set()
        return result

    @app.post("/api/artifacts/{artifact_id}/attachments")
    async def attach(
        artifact_id: str,
        request: Request,
        name: str = Query(min_length=1, max_length=1024),
        who=Depends(browser),
    ):
        limit = settings.max_attachment
        too_large = Problem(413, "FILE_TOO_LARGE", f"A file can have at most {limit // 2**20} MB")
        if int(request.headers.get("content-length") or 0) > limit:
            raise too_large
        staged = store.root / "staging" / secrets.token_hex(16)
        try:
            size = 0
            with staged.open("xb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise too_large
                    out.write(chunk)
            return await run_in_threadpool(
                answers.attach,
                artifact_id,
                name,
                request.headers.get("content-type", ""),
                staged,
                size,
            )
        finally:
            staged.unlink(missing_ok=True)

    @app.get("/api/artifacts/{artifact_id}/attachments/{file_id}")
    def attachment(artifact_id: str, file_id: str, who=Depends(identity)):
        path, name = answers.attachment(artifact_id, file_id)
        # Never rendered on the portal's origin, whatever the person attached.
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=name,
            headers={"Content-Security-Policy": "sandbox"},
        )

    @app.get("/api/answers/pending")
    async def pending(wait: float = Query(0, ge=0, le=60), who=Depends(relay)):
        arrived = app.state.answered
        items = await run_in_threadpool(answers.pending)
        if not items and wait:
            try:
                await asyncio.wait_for(arrived.wait(), wait)
            except TimeoutError:
                pass
            items = await run_in_threadpool(answers.pending)
        return {"items": items}

    @app.post("/api/artifacts/{artifact_id}/answers/{number}/delivery")
    def delivery(artifact_id: str, number: int, data: DeliveryInput, who=Depends(relay)):
        answers.settle(artifact_id, number, data.error)
        return {"ok": True}

    @app.get("/api/artifacts/{artifact_id}/lineage")
    def lineage(artifact_id: str, who=Depends(identity)):
        return store.lineage(artifact_id)

    @app.post("/api/artifacts/{artifact_id}/copy")
    def copy(artifact_id: str, data: CopyInput, who=Depends(writer)):
        return store.copy(who["owner"], artifact_id, data.revision, data.title)

    @app.post("/api/artifacts/{artifact_id}/pin")
    def pin(artifact_id: str, data: PinInput, who=Depends(writer)):
        owner = store.describe(artifact_id)["owner"] if who["scope"] == "admin" else who["owner"]
        return store.pin(artifact_id, owner, data.pinned)

    @app.post("/api/artifacts/{artifact_id}/revive")
    def revive(artifact_id: str, who=Depends(writer)):
        owner = store.describe(artifact_id)["owner"] if who["scope"] == "admin" else who["owner"]
        return store.revive(artifact_id, owner)

    @app.post("/api/artifacts/{artifact_id}/archive")
    def archive(artifact_id: str, who=Depends(writer)):
        owner = store.describe(artifact_id)["owner"] if who["scope"] == "admin" else who["owner"]
        return store.archive(artifact_id, owner)

    @app.delete("/api/artifacts/{artifact_id}")
    def delete(artifact_id: str, who=Depends(writer)):
        owner = store.describe(artifact_id)["owner"] if who["scope"] == "admin" else who["owner"]
        return store.delete(artifact_id, owner)

    @app.post("/api/artifacts/{artifact_id}/open")
    def open_artifact(
        artifact_id: str,
        revision: int | None = Query(None, ge=1),
        path: str | None = None,
        who=Depends(signed_in),
    ):
        with store.transaction() as db:
            # Only a human's deliberate open renews retention.
            find = store._artifact if who["scope"] == "admin" else store._serving
            artifact = find(db, artifact_id)
            rev = store._revision(db, artifact, revision)
            path = rev["entry"] if path is None else path
            if path not in rev["files"]:
                raise Problem(404, "FILE_NOT_FOUND", "Artifact asset not found")
        if who["scope"] == "admin":
            store.open(artifact_id)
        token = secrets.token_urlsafe(32)
        with store.transaction() as db:
            db.execute("DELETE FROM views WHERE expires<=?", (store.clock(),))
            db.execute(
                "INSERT INTO views VALUES (?,?,?,?,?)",
                (
                    digest(token),
                    artifact_id,
                    rev["number"],
                    who["session"],
                    store.clock() + settings.session_seconds,
                ),
            )
        path = quote(path, safe="/")
        package_url = f"{settings.content_origin}/v/{token}/"
        return {
            "view_url": f"{package_url}{path}",
            "package_url": package_url,
            "sandbox": CONTENT_SANDBOX,
        }

    @app.api_route("/v/{token}/{path:path}", methods=["GET", "HEAD"])
    def content(token: str, path: str):
        with store.transaction() as db:
            view = db.execute(
                "SELECT v.* FROM views v JOIN (SELECT hash, expires FROM sessions UNION ALL "
                "SELECT hash, expires FROM viewer_sessions) s ON s.hash=v.session_hash "
                "WHERE v.token=? AND v.expires>? AND s.expires>?",
                (digest(token), store.clock(), store.clock()),
            ).fetchone()
            if view is None:
                raise Problem(401, "VIEW_EXPIRED", "Open the artifact through Artiport again")
            asset = store.content_path(db, view["artifact_id"], view["revision"], path)
            media_type = content_type(asset.name)
            headers = content_headers(f"{settings.content_origin}/v/{token}/")
            if media_type.startswith(("audio/", "video/")):
                headers["Access-Control-Expose-Headers"] = "Accept-Ranges, Content-Range"
                return FileResponse(asset, media_type=media_type, headers=headers)
            data = asset.read_bytes()
        if media_type == "text/html":
            insertion = navigation_offset(data)

            def chunks():
                source = memoryview(data)
                for part in (
                    source[:insertion],
                    b"<script>" + navigation + b"</script>",
                    source[insertion:],
                ):
                    for offset in range(0, len(part), 65536):
                        yield part[offset : offset + 65536]

            return StreamingResponse(chunks(), media_type=media_type, headers=headers)
        return Response(data, media_type=media_type, headers=headers)

    @app.get("/api/artifacts/{artifact_id}/download")
    def download(artifact_id: str, revision: int | None = Query(None, ge=1), who=Depends(identity)):
        rev, output = store.export_package(artifact_id, revision)
        return Response(
            output,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{artifact_id}.zip"'},
        )

    @app.get("/api/artifacts/{artifact_id}/pdf")
    async def pdf(
        artifact_id: str, revision: int | None = Query(None, ge=1), who=Depends(identity)
    ):
        if pdf_lock.locked():
            raise Problem(503, "EXPORT_BUSY", "Another PDF is rendering; try again shortly")
        async with pdf_lock:
            rev, package = await run_in_threadpool(store.export_package, artifact_id, revision)
            try:
                async with asyncio.timeout(40), httpx.AsyncClient(timeout=35) as client:
                    response = await client.post(
                        f"{settings.renderer_url}/pdf",
                        params={"entry": rev["entry"]},
                        content=package,
                        headers={"Content-Type": "application/zip"},
                    )
            except (httpx.TransportError, TimeoutError) as error:
                raise Problem(503, "RENDERER_UNAVAILABLE", "PDF renderer is unavailable") from error
            if not response.is_success:
                failure = response.json()["error"]
                raise Problem(response.status_code, failure["code"], failure["message"])
        return Response(
            response.content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{artifact_id}-r{rev["number"]}.pdf"'
                )
            },
        )

    @app.get("/api/sync")
    def sync(
        after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200), who=Depends(identity)
    ):
        return store.feed(after, limit)

    @app.get("/api/inventory")
    def inventory(who=Depends(identity)):
        with store.transaction() as db:
            return {
                "instance_id": db.execute(
                    "SELECT value FROM settings WHERE key='instance_id'"
                ).fetchone()[0],
                "ids": [
                    row[0] for row in db.execute("SELECT id FROM artifacts WHERE state!='deleted'")
                ],
                "cursor": db.execute("SELECT coalesce(max(sequence),0) FROM events").fetchone()[0],
            }

    @app.get("/llms.txt")
    def guide():
        return FileResponse(
            str(files("artiport").joinpath("web/guide.md")), media_type="text/plain"
        )

    @app.get("/{path:path}")
    def portal(path: str):
        if path in {
            "app.js",
            "style.css",
            "theme.js",
            "theme.css",
            "artifact.css",
            "questions.html",
        }:
            return FileResponse(str(files("artiport").joinpath(f"web/{path}")))
        if path == "" or path.startswith("a/"):
            return FileResponse(str(files("artiport").joinpath("web/index.html")))
        return Response(status_code=404)

    return app
