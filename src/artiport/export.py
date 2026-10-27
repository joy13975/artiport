import asyncio
import io
import json
import logging
import mimetypes
import os
import signal
import subprocess
import sys
import time
import zipfile
from urllib.parse import quote, unquote, urlsplit

import psutil
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright
from starlette.concurrency import run_in_threadpool

from artiport.config import Settings, content_headers
from artiport.store import Problem

PRINT_LAYOUT = """() => {
  const set = (node, rules) => Object.entries(rules).forEach(([name, value]) =>
    node.style.setProperty(name, value, 'important'));
  const targets = [...document.querySelectorAll('table, pre')].map(node => {
    const clips = [];
    for (let parent = node; parent; parent = parent.parentElement) {
      const css = getComputedStyle(parent);
      if (/auto|scroll|hidden|clip/.test(css.overflowX + ' ' + css.overflowY)) clips.push(parent);
    }
    return {node, clips};
  });
  for (const {node, clips} of targets) {
    if (!clips.length) continue;
    for (const clip of clips) set(clip, {overflow:'visible', height:'auto', 'max-height':'none'});
    if (node.tagName === 'PRE') {
      set(node, {'white-space':'pre-wrap', 'overflow-wrap':'anywhere', 'max-width':'100%'});
    } else {
      set(node, {width:'100%', 'max-width':'100%', 'table-layout':'fixed'});
      for (const cell of node.querySelectorAll('th, td, col')) set(cell,
        {width:'auto', 'min-width':'0', 'white-space':'normal', 'overflow-wrap':'anywhere'});
    }
  }
}"""


async def render_pdf(package, entry):
    origin = "https://artifact.invalid"
    failures = []
    archive = zipfile.ZipFile(io.BytesIO(package))

    async def resource(route):
        url = urlsplit(route.request.url)
        if f"{url.scheme}://{url.netloc}" != origin or route.request.method != "GET":
            failures.append("The artifact requested a resource outside its package")
            await route.abort()
            return
        try:
            path = unquote(url.path).removeprefix("/")
            body = archive.read(path)
        except KeyError:
            failures.append(f"Packaged asset is missing: {path}")
            await route.fulfill(status=404, body="Packaged asset is missing")
            return
        await route.fulfill(
            body=body,
            content_type=mimetypes.guess_type(path)[0] or "application/octet-stream",
            headers=content_headers(f"{origin}/"),
        )

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                context = await browser.new_context(
                    service_workers="block", accept_downloads=False, color_scheme="light"
                )
                await context.route("**/*", resource)
                page = await context.new_page()
                await page.emulate_media(media="print", reduced_motion="reduce")
                page.on("pageerror", lambda error: failures.append(str(error)))
                page.set_default_timeout(15000)
                await page.goto(f"{origin}/{quote(entry, safe='/')}", wait_until="networkidle")
                await page.evaluate("document.fonts.ready")
                if failures:
                    raise Problem(422, "EXPORT_FAILED", failures[0])
                for frame in page.frames:
                    await frame.evaluate(PRINT_LAYOUT)
                output = await page.pdf(
                    format="A4",
                    margin={edge: "12mm" for edge in ("top", "right", "bottom", "left")},
                    print_background=True,
                    prefer_css_page_size=True,
                )
                if failures:
                    raise Problem(422, "EXPORT_FAILED", failures[0])
                return output
            finally:
                await browser.close()
    except BrowserError as error:
        raise Problem(503, "EXPORT_FAILED", f"PDF rendering failed: {error}") from error
    finally:
        archive.close()


def supervise(package, entry):
    deadline = time.monotonic() + 25
    process = subprocess.Popen(
        [sys.executable, "-m", "artiport.export", entry],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        output, errors = process.communicate(
            package, timeout=max(0.01, deadline - time.monotonic())
        )
        if process.returncode:
            try:
                failure = json.loads(errors)
            except json.JSONDecodeError as error:
                logging.getLogger("artiport").error(
                    "PDF worker failed: %s", errors.decode(errors="replace")
                )
                raise Problem(503, "EXPORT_FAILED", "PDF worker failed") from error
            raise Problem(failure["status"], failure["code"], failure["message"])
        return output
    except subprocess.TimeoutExpired as error:
        raise Problem(504, "EXPORT_TIMEOUT", "PDF rendering timed out") from error
    finally:
        try:
            children = psutil.Process(process.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            children = []
        groups = {process.pid}
        for child in children:
            try:
                groups.add(os.getpgid(child.pid))
            except ProcessLookupError:
                pass
        for group in groups:
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=5)
        _, alive = psutil.wait_procs(children, timeout=3)
        if alive:
            raise Problem(503, "EXPORT_CLEANUP_FAILED", "PDF worker did not terminate")


def renderer_app():
    app = FastAPI(docs_url=None, redoc_url=None)
    settings = Settings.environment()
    lock = asyncio.Lock()

    @app.exception_handler(Problem)
    async def problem(request, error):
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}}, status_code=error.status
        )

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/pdf")
    async def pdf(request: Request, entry: str):
        if lock.locked():
            raise Problem(503, "EXPORT_BUSY", "Another PDF is rendering; try again shortly")
        async with lock:
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > settings.max_expanded:
                    raise Problem(413, "PACKAGE_TOO_LARGE", "Export package exceeds size limit")
            output = await run_in_threadpool(supervise, bytes(body), entry)
        return Response(output, media_type="application/pdf")

    return app


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(asyncio.run(render_pdf(sys.stdin.buffer.read(), sys.argv[1])))
    except Problem as error:
        print(
            json.dumps({"status": error.status, "code": error.code, "message": error.message}),
            file=sys.stderr,
        )
        raise SystemExit(1) from error
