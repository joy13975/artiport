import hashlib
import io
import os
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from playwright.sync_api import sync_playwright
from pypdf import PdfReader, PdfWriter

from artiport.auth import Auth
from artiport.config import Settings
from artiport.store import HUMAN_OWNER, Store


def check_media(page, content):
    # A running Web Audio clock alone can mean silence on an iPhone in Silent Mode.
    content.locator("body").evaluate("""body => {
        const button = document.createElement('button');
        button.textContent = 'Play sample';
        const video = document.createElement('video');
        video.controls = video.muted = true;
        body.prepend(button, video);
        button.onclick = async () => {
            const context = new AudioContext();
            const oscillator = context.createOscillator(), gain = context.createGain();
            gain.gain.value = 0.001;
            oscillator.connect(gain).connect(context.destination);
            oscillator.start();
            oscillator.stop(context.currentTime + 0.1);
            oscillator.onended = () => context.close();
            const canvas = document.createElement('canvas');
            video.srcObject = canvas.captureStream();
            canvas.getContext('2d').fillRect(0, 0, 16, 16);
            await Promise.all([context.resume(), video.play()]);
            button.textContent = 'Playing';
        };
    }""")
    content.get_by_role("button", name="Play sample").click()
    content.get_by_role("button", name="Playing").wait_for()
    assert (
        page.evaluate("navigator.audioSession.type"),
        content.locator("video").evaluate(
            "v => v.playsInline && v.muted && v.controls && !v.paused"
        ),
    ) == ("playback", True)


@pytest.mark.parametrize(
    "engine,scenario",
    [
        ("chromium", "standard"),
        ("webkit", "standard"),
        ("webkit", "top-control"),
        ("webkit", "artifact-style"),
        ("webkit", "multipage"),
        ("chromium", "multipage"),
        ("webkit", "stored-theme"),
    ],
)
def test_browser_assets_reload_and_passkey_signin(tmp_path, engine, scenario, renderer):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        settings = Settings(
            tmp_path, f"http://localhost:{port}", f"http://127.0.0.1:{port}", renderer_url=renderer
        )
        store = Store(settings)
        Auth(store).initialize("temporary-browser-password")
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            prefix = '<button id="top">Top control</button>' if scenario == "top-control" else ""
            if scenario == "artifact-style":
                prefix = "<style>body>div{display:none!important}</style>"
            html = (
                prefix + '<p id="result"></p><button id="counter">0</button>'
                '<a href="second.html">Next page</a>'
                '<button id="slide">Slide 3</button>'
                '<a href="pages/second%20page.html?filter=blue#detail">Nested page</a>'
                '<script type="module" nonce="report-script" src="app.js"></script>'
            )
            if scenario == "standard":
                html = (
                    '<!doctype html><html lang="en"><head id="report-head" '
                    'data-owner="report" data-note="heading > excerpt">'
                    '<meta http-equiv="Content-Security-Policy" '
                    'content="script-src &apos;nonce-report-script&apos; &apos;unsafe-eval&apos;">'
                    '<meta name="viewport" '
                    'content="width=device-width, initial-scale=1">'
                    '<style>h1{font-size:19px}</style><link rel="stylesheet" href="artiport.css">'
                    "</head><body><main><h1>Responsive report</h1>"
                    + html
                    + '<label for="report-filter">Filter report</label><input id="report-filter">'
                    '<button id="fullscreen">Full screen</button>'
                    '<a href="https://source.example/report">External source</a>'
                    '<svg width="150" height="40"><a href="https://source.example/report">'
                    '<text y="20">Diagram source</text></a></svg>'
                    f'<a href="{settings.origin}/">Artifact library</a>'
                    '<button id="source">Script source</button>'
                    '<img alt="Wide chart" src="chart.svg" width="1600" height="200">'
                    '<iframe title="Embedded preview" width="1600" height="120" '
                    'src="embedded.html"></iframe>'
                    '<div class="grid" hidden><p>Hidden sentinel</p></div>'
                    '<p hidden="until-found">Findable detail</p>'
                    '<pre tabindex="0" aria-label="Code example"><code>'
                    + "long_code_line_"
                    * 40
                    + "</code></pre>"
                    '<div class="table-scroll" tabindex="0" role="region" '
                    'aria-label="Comparison"><table><caption>Wide comparison</caption><tbody><tr>'
                    + "".join(
                        '<th style="white-space:nowrap">Long column heading</th>' for _ in range(8)
                    )
                    + "</tr><tr>"
                    + "<td>Value</td>" * 8
                    + "</tr></tbody></table></div>"
                )
                archive.writestr(
                    "artiport.css",
                    Path(__file__)
                    .parents[1]
                    .joinpath("src/artiport/web/artifact.css")
                    .read_bytes(),
                )
                archive.writestr(
                    "chart.svg",
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 200">'
                    '<rect width="1600" height="200" fill="#1455cc"/></svg>',
                )
                archive.writestr(
                    "embedded.html",
                    "<p>Packaged embedded content</p>"
                    '<a href="one-pager.pdf?view=1#page=1">Embedded PDF</a>',
                )
                html += (
                    '<a href="one-pager.pdf?view=1#page=1">1-page PDF</a>'
                    '<a href="one-pager%2E%70%64%66?view=1#page=1">Encoded PDF</a>'
                    "</main></body></html>"
                )
                html = "<!--" + "<head>Not markup</head>" * 8192 + "-->\n" + html
                pdf = io.BytesIO()
                writer = PdfWriter()
                writer.add_blank_page(width=300, height=300)
                writer.write(pdf)
                archive.writestr("one-pager.pdf", pdf.getvalue())
            archive.writestr("index.html", html)
            archive.writestr("second.html", "<h1>Second page</h1>" + html)
            archive.writestr(
                "pages/second page.html",
                '<!doctype html><h1>Nested page</h1><p id="route"></p>'
                '<script>document.querySelector("#route").textContent='
                "location.search+location.hash</script>",
            )
            archive.writestr("data.json", '{"value":"loaded"}')
            archive.writestr(
                "app.js",
                "const d=await(await fetch('./data.json')).json();"
                "document.querySelector('#result').textContent=d.value;"
                "document.querySelector('#counter').onclick=e=>e.target.textContent='1';"
                "document.querySelector('#slide').onclick=()=>history.replaceState(null,'','#3');"
                "const fullscreen=document.querySelector('#fullscreen');"
                "if(fullscreen) fullscreen.onclick=()=>document.fullscreenElement?"
                "document.exitFullscreen():document.documentElement.requestFullscreen();"
                "const source=document.querySelector('#source');"
                "if(source) source.onclick=()=>window.open('https://source.example/report');"
                "if(document.querySelector('#top')) document.querySelector('#top').onclick="
                "e=>e.target.textContent='Top control worked';",
            )
        artifact = store.publish(
            "browser-check",
            package.getvalue(),
            "Browser behavior",
            description="D" * 4000 if scenario == "standard" else "",
            project="P" * 160 if scenario == "standard" else "",
        )
        env = {
            **os.environ,
            "ARTIPORT_DATA": str(tmp_path),
            "ARTIPORT_ORIGIN": settings.origin,
            "ARTIPORT_CONTENT_ORIGIN": settings.content_origin,
            "ARTIPORT_RENDERER_URL": settings.renderer_url,
        }
        with (tmp_path / "server.log").open("w") as log:
            process = subprocess.Popen(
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
                        if httpx.get(settings.origin + "/health", timeout=0.1).status_code == 200:
                            break
                    except httpx.TransportError:
                        time.sleep(0.02)
                else:
                    raise RuntimeError((tmp_path / "server.log").read_text())
                if scenario == "standard":
                    starter = httpx.get(settings.origin + "/artifact.css")
                    starter.raise_for_status()
                    assert starter.headers["content-type"].startswith("text/css")
                    assert (
                        hashlib.sha256(starter.content).hexdigest()
                        == artifact["revisions"][0]["files"]["artiport.css"]["sha256"]
                    )
                with sync_playwright() as playwright:
                    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                    browser = getattr(playwright, engine).launch(
                        **(
                            {"executable_path": str(chrome)}
                            if engine == "chromium" and chrome.exists()
                            else {}
                        )
                    )
                    page = browser.new_page(color_scheme="dark")
                    page.set_default_timeout(3000)
                    if scenario == "stored-theme":
                        page.goto(settings.origin)
                        page.evaluate("localStorage.setItem('artiport-theme', 'sepia')")
                    page.goto(artifact["url"])
                    if scenario == "standard":
                        for width in (320, 390, 768, 1280):
                            page.set_viewport_size({"width": width, "height": 844})
                            signin = page.get_by_role("button", name="Sign in with a passkey")
                            signin.wait_for()
                            assert signin.bounding_box()["height"] >= 44
                            assert (
                                signin.bounding_box()["y"] + signin.bounding_box()["height"] <= 844
                            )
                            assert page.evaluate(
                                "document.documentElement.scrollWidth <= innerWidth"
                            )
                    page.get_by_text("Can’t use a passkey?").click()
                    page.get_by_label("Recovery password", exact=True).fill(
                        "temporary-browser-password"
                    )
                    page.get_by_role("button", name="Sign in with password").click()
                    content = page.frame_locator("iframe")
                    content.get_by_text("loaded", exact=True).wait_for()
                    if scenario == "standard":
                        assert content.locator("head").evaluate(
                            "e => [e.id, e.dataset.owner, e.dataset.note, document.compatMode]"
                        ) == ["report-head", "report", "heading > excerpt", "CSS1Compat"]
                        if engine == "webkit":
                            check_media(page, content)
                            page.reload()
                            content.get_by_text("loaded", exact=True).wait_for()
                        original_url = page.url
                        if engine == "chromium":
                            fullscreen = content.get_by_role(
                                "button", name="Full screen", exact=True
                            )
                            fullscreen.click()
                            page.locator("iframe:fullscreen").wait_for()
                            assert content.locator("html").evaluate(
                                "el => document.fullscreenElement === el"
                            )
                            fullscreen.click()
                            page.locator("iframe:fullscreen").wait_for(state="detached")
                        pdf_pages = []
                        for link, use_keyboard in (
                            (content.get_by_role("link", name="1-page PDF", exact=True), False),
                            (content.get_by_role("link", name="Encoded PDF", exact=True), True),
                            (
                                content.frame_locator("iframe").get_by_role(
                                    "link", name="Embedded PDF", exact=True
                                ),
                                False,
                            ),
                        ):
                            page.bring_to_front()
                            with (
                                page.context.expect_event(
                                    "response",
                                    predicate=lambda response: unquote(response.url).endswith(
                                        "/one-pager.pdf?view=1"
                                    ),
                                    timeout=3000,
                                ) as pdf_response,
                                page.expect_popup(timeout=3000) as opened_pdf,
                            ):
                                if use_keyboard:
                                    link.press("Enter")
                                else:
                                    link.click()
                            pdf_page = opened_pdf.value
                            pdf_pages.append(pdf_page)
                            pdf_page.set_default_timeout(3000)
                            if engine == "chromium":
                                pdf_page.wait_for_url(
                                    lambda url: unquote(url).endswith(
                                        "/one-pager.pdf?view=1#page=1"
                                    )
                                )
                            assert pdf_page.evaluate("window.opener === null")
                            assert pdf_response.value.status == 200
                            downloaded = page.context.request.get(pdf_response.value.url)
                            assert downloaded.headers["content-type"].startswith("application/pdf")
                            assert downloaded.body() == pdf.getvalue()
                            assert page.url == original_url
                        page.context.route(
                            "https://source.example/**",
                            lambda route: route.fulfill(
                                content_type="text/html", body="<h1>Cited source</h1>"
                            ),
                        )
                        for link, heading in (
                            (content.get_by_role("link", name="External source"), "Cited source"),
                            (content.get_by_text("Diagram source"), "Cited source"),
                            (content.get_by_role("button", name="Script source"), "Cited source"),
                            (
                                content.get_by_role("link", name="Artifact library"),
                                "Artifacts",
                            ),
                        ):
                            page.bring_to_front()
                            with page.expect_popup(timeout=3000) as opened_link:
                                link.click()
                            opened_link.value.get_by_role(
                                "heading", name=heading, exact=True
                            ).wait_for(timeout=3000)
                            assert opened_link.value.evaluate("self.origin") != "null"
                            assert page.url == original_url
                            opened_link.value.close()
                        content.get_by_role("button", name="0", exact=True).click()
                        content.get_by_role("button", name="1", exact=True).wait_for()
                        for pdf_page in pdf_pages:
                            pdf_page.close()
                        assert store.content(artifact["id"], 1, "index.html") == html.encode()
                    if scenario == "top-control":
                        content.get_by_role("button", name="Top control", exact=True).click()
                        content.get_by_role(
                            "button", name="Top control worked", exact=True
                        ).wait_for()
                    system_band = page.get_by_role("navigation", name="Artiport", exact=True)
                    system_color = system_band.evaluate("e => getComputedStyle(e).backgroundColor")
                    page.get_by_role("link", name="Manage artifact", exact=True).click()
                    page.get_by_role("link", name="Open artifact", exact=True).wait_for()
                    if scenario == "standard":
                        assert not page.get_by_role(
                            "button", name="Copy permanent link"
                        ).is_visible()
                        for width in (320, 390, 768):
                            page.set_viewport_size({"width": width, "height": 844})
                            opening = page.get_by_role("link", name="Open artifact", exact=True)
                            more = page.get_by_role("button", name="Artifact actions", exact=True)
                            left, right = opening.bounding_box(), more.bounding_box()
                            assert abs(left["y"] - right["y"]) <= 1
                            assert left["height"] == right["height"] >= 44
                            assert page.evaluate(
                                "document.documentElement.scrollWidth <= innerWidth"
                            )
                        more.focus()
                        page.keyboard.press("Enter")
                        page.get_by_role("button", name="Pin to keep", exact=True).click()
                        page.get_by_text("active · pinned", exact=True).wait_for()
                        assert page.get_by_role("button", name="Artifact actions").evaluate(
                            "e => e === document.activeElement"
                        )
                        page.get_by_role("button", name="Artifact actions", exact=True).click()
                        page.keyboard.press("Escape")
                        assert not page.get_by_role("button", name="Unpin", exact=True).is_visible()
                    if scenario == "standard" and engine == "webkit":
                        page.get_by_role("button", name="Artifact actions").click()
                        page.get_by_role("button", name="Unpin", exact=True).click()
                        page.get_by_text("active", exact=True).wait_for()
                        last_used = store.describe(artifact["id"])["last_used"]
                        store.clock = lambda: last_used + settings.dormant_days * 86400 + 1
                        store.gc()
                        page.reload()
                        revive = page.get_by_role("button", name="Revive artifact", exact=True)
                        revive.focus()
                        page.keyboard.press("Enter")
                        opening = page.get_by_role("link", name="Open artifact", exact=True)
                        opening.wait_for()
                        assert opening.evaluate("e => e === document.activeElement")
                    if scenario == "standard" and engine == "chromium":
                        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
                        page.get_by_role("button", name="Artifact actions").click()
                        page.get_by_role("button", name="Copy permanent link").click()
                        page.get_by_role("status").filter(has_text="Link copied").wait_for()
                        assert (
                            page.evaluate("navigator.clipboard.readText()")
                            == artifact["revisions"][0]["url"]
                        )
                    dark = page.locator("html").evaluate("e => getComputedStyle(e).backgroundColor")
                    page.get_by_role("button", name="Account options").click()
                    page.get_by_role("button", name="Settings", exact=True).click()
                    if scenario == "standard":
                        page.set_viewport_size({"width": 390, "height": 844})
                        page.get_by_label("Task namespace", exact=True).fill(HUMAN_OWNER)
                        page.get_by_role("button", name="Create token", exact=True).click()
                        error = page.get_by_role("alert")
                        error.wait_for(state="visible")
                        assert error.evaluate(
                            "e => { const r = e.getBoundingClientRect(); "
                            "return e.contains(document.elementFromPoint("
                            "r.x + r.width / 2, r.y + r.height / 2)); }"
                        )
                        assert not page.get_by_label("New task token", exact=True).is_visible()
                    theme = page.get_by_label("Theme", exact=True)
                    assert theme.input_value() == "system"
                    theme.select_option("light")
                    light = page.locator("html").evaluate(
                        "e => getComputedStyle(e).backgroundColor"
                    )
                    assert light != dark
                    page.reload()
                    page.get_by_role("button", name="Account options").click()
                    page.get_by_role("button", name="Settings", exact=True).click()
                    assert page.get_by_label("Theme", exact=True).input_value() == "light"
                    assert (
                        page.locator("html").evaluate("e => getComputedStyle(e).backgroundColor")
                        == light
                    )
                    page.get_by_label("Theme", exact=True).select_option("dark")
                    page.emulate_media(color_scheme="light")
                    assert (
                        page.locator("html").evaluate("e => getComputedStyle(e).backgroundColor")
                        == dark
                    )
                    page.get_by_role("button", name="Close settings").click()
                    with page.expect_popup() as opened:
                        page.get_by_role("link", name="Open artifact", exact=True).click()
                    report = opened.value
                    report.bring_to_front()
                    report_content = report.frame_locator("iframe")
                    report_content.get_by_text("loaded", exact=True).wait_for()
                    if scenario == "standard" and engine == "chromium":
                        report.get_by_role("button", name="Enter fullscreen", exact=True).click()
                        report.locator("html:fullscreen").wait_for()
                        band = report.get_by_role("navigation", name="Artiport", exact=True)
                        band.wait_for(state="hidden", timeout=3000)
                        assert report.locator("iframe").bounding_box()["height"] == report.evaluate(
                            "innerHeight"
                        )
                        report.evaluate("document.exitFullscreen()")
                        report.locator("html:fullscreen").wait_for(state="detached")
                        band.wait_for(state="visible", timeout=3000)
                        entry_url = report.url
                        report.goto(entry_url.rsplit("/", 1)[0] + "/chart.svg")
                        report.frame_locator("iframe").locator("svg").wait_for()
                        report.get_by_role("button", name="Enter fullscreen", exact=True).click()
                        report.locator("html:fullscreen").wait_for()
                        band = report.get_by_role("navigation", name="Artiport", exact=True)
                        band.wait_for(state="hidden", timeout=3000)
                        assert report.locator("iframe").bounding_box()["height"] == report.evaluate(
                            "innerHeight"
                        )
                        report.evaluate("document.exitFullscreen()")
                        report.locator("html:fullscreen").wait_for(state="detached")
                        band.wait_for(state="visible", timeout=3000)
                        report.goto(entry_url)
                        report_content.get_by_text("loaded", exact=True).wait_for()
                        view_url = report.locator("iframe").get_attribute("src")
                        report.evaluate(
                            "data => new Promise(resolve => {"
                            "window.addEventListener('message', "
                            "() => queueMicrotask(resolve), {once:true});"
                            "window.postMessage(data, '*');})",
                            {
                                "type": "artiport-location",
                                "url": view_url.replace("index.html", "second.html"),
                            },
                        )
                        assert report.url == entry_url
                        report_content.get_by_role(
                            "heading", name="Responsive report", exact=True
                        ).wait_for()
                        report.evaluate(
                            "() => {window.rejectedMessage = new Promise(resolve => "
                            "window.addEventListener('message', "
                            "() => queueMicrotask(resolve), {once:true}));}"
                        )
                        report_content.locator("html").evaluate(
                            "(_, data) => window.parent.postMessage(data, '*')",
                            {
                                "type": "artiport-location",
                                "url": view_url.replace("/v/", "/v/another-package/"),
                            },
                        )
                        report.evaluate("() => window.rejectedMessage")
                        assert report.url == entry_url
                        report_content.get_by_role(
                            "heading", name="Responsive report", exact=True
                        ).wait_for()
                    if scenario == "standard":
                        report.set_viewport_size({"width": 320, "height": 844})
                        exporting = report.get_by_role("button", name="Export artifact", exact=True)
                        exporting.click()
                        assert report.evaluate("document.documentElement.scrollWidth <= innerWidth")
                        report.keyboard.press("Escape")
                        assert exporting.evaluate("e => e === document.activeElement")
                        exporting.click()
                        with report.expect_download() as downloaded:
                            report.get_by_role("button", name="HTML + assets (.zip)").click()
                        with zipfile.ZipFile(downloaded.value.path()) as exported:
                            assert exported.read("index.html") == html.encode()
                            assert exported.read("data.json") == b'{"value":"loaded"}'
                        exporting.click()
                        with report.expect_download() as downloaded:
                            report.get_by_role("button", name="PDF (.pdf)").click()
                        assert downloaded.value.suggested_filename.endswith("-r1.pdf")
                        pdf = PdfReader(downloaded.value.path())
                        text = "".join(page.extract_text() for page in pdf.pages)
                        assert "Responsive report" in text and "loaded" in text
                        assert "Manage artifact" not in text
                        content_frame = report.locator("iframe").element_handle().content_frame()
                        assert not report_content.get_by_text("Hidden sentinel").is_visible()
                        if engine == "chromium":
                            assert report_content.locator("html").evaluate(
                                "() => window.find('Findable detail')"
                            )
                        for width in (320, 390, 768):
                            report.set_viewport_size({"width": width, "height": 844})
                            assert report_content.locator("html").evaluate(
                                "e => e.scrollWidth <= innerWidth"
                            )
                            report_content.get_by_role("table", name="Wide comparison").wait_for()
                            scroller = report_content.get_by_role("region", name="Comparison")
                            scroller.focus()
                            assert scroller.evaluate("e => e === document.activeElement")
                            scroller.evaluate("e => e.scrollLeft = 0")
                            scroller.press("Alt+ArrowRight" if engine == "webkit" else "ArrowRight")
                            content_frame.wait_for_function(
                                "document.querySelector('.table-scroll').scrollLeft > 0",
                                timeout=1000,
                            )
                            report_content.locator("pre").focus()
                            assert report_content.locator("pre").evaluate(
                                "e => e === document.activeElement"
                            )
                            assert (
                                report_content.get_by_role(
                                    "heading", name="Responsive report"
                                ).evaluate("e => getComputedStyle(e).fontSize")
                                == "19px"
                            )
                            assert (
                                report_content.get_by_label("Filter report").bounding_box()[
                                    "height"
                                ]
                                >= 44
                            )
                        dark_report = report_content.locator("html").evaluate(
                            "e => getComputedStyle(e).backgroundColor"
                        )
                        report.emulate_media(color_scheme="light")
                        assert (
                            report_content.locator("html").evaluate(
                                "e => getComputedStyle(e).backgroundColor"
                            )
                            != dark_report
                        )
                        report.emulate_media(color_scheme="dark")
                    band = report.get_by_role("link", name="Manage artifact", exact=True)
                    assert band.get_attribute("href") == artifact["revisions"][0]["details_url"]
                    assert band.evaluate("e => getComputedStyle(e).colorScheme") == "dark"
                    assert (
                        report.get_by_role("navigation", name="Artiport", exact=True).evaluate(
                            "e => getComputedStyle(e).backgroundColor"
                        )
                        == system_color
                    )
                    if scenario == "multipage":
                        report.emulate_media(color_scheme="light")
                        report_content.get_by_role("link", name="Next page", exact=True).click()
                        report_content.get_by_role(
                            "heading", name="Second page", exact=True
                        ).wait_for()
                        report.wait_for_url("**/open/second.html", timeout=3000)
                        report.go_back()
                        report_content.get_by_text("loaded", exact=True).wait_for()
                        report_content.get_by_role(
                            "heading", name="Second page", exact=True
                        ).wait_for(state="hidden")
                        report.wait_for_url("**/open/index.html", timeout=3000)
                        report.go_forward()
                        report_content.get_by_role(
                            "heading", name="Second page", exact=True
                        ).wait_for()
                        report.wait_for_url("**/open/second.html", timeout=3000)
                        report.reload()
                        report_content.get_by_role(
                            "heading", name="Second page", exact=True
                        ).wait_for()
                        report_content.get_by_role("button", name="Slide 3", exact=True).click()
                        report.wait_for_url("**/open/second.html#3", timeout=3000)
                        report.reload()
                        report_content.get_by_role(
                            "heading", name="Second page", exact=True
                        ).wait_for()
                        assert (
                            report_content.locator("html").evaluate("() => location.hash") == "#3"
                        )
                        assert (
                            report.get_by_role("link", name="Manage artifact", exact=True).evaluate(
                                "e => getComputedStyle(e).colorScheme"
                            )
                            == "dark"
                        )
                        report_content.get_by_role("link", name="Nested page", exact=True).click()
                        report.wait_for_url(
                            "**/open/pages/second%20page.html?filter=blue#detail", timeout=3000
                        )
                        report.reload()
                        report_content.get_by_text("?filter=blue#detail", exact=True).wait_for()
                        deep_link = report.url
                        report.goto(artifact["url"])
                        report_content.get_by_text("loaded", exact=True).wait_for()
                        report.goto(deep_link)
                        report_content.get_by_text("?filter=blue#detail", exact=True).wait_for()
                        report.goto(artifact["url"])
                        report_content.get_by_text("loaded", exact=True).wait_for()
                    before = report.locator("iframe").bounding_box()
                    report.get_by_role("button", name="Dismiss Artiport bar").click()
                    assert not band.is_visible()
                    after = report.locator("iframe").bounding_box()
                    assert after["y"] < before["y"] and after["height"] > before["height"]
                    report_content.get_by_role("button", name="0", exact=True).click()
                    report_content.get_by_role("button", name="1", exact=True).wait_for()
                    report.reload()
                    report_content.get_by_role("button", name="0", exact=True).wait_for()
                    report.goto(artifact["revisions"][0]["url"])
                    report_content.get_by_text("loaded", exact=True).wait_for()
                    page.get_by_role("link", name="Open artifact", exact=True).wait_for()
                    report.close()
                    page.bring_to_front()
                    if engine == "chromium":
                        cdp = page.context.new_cdp_session(page)
                        cdp.send("WebAuthn.enable")
                        cdp.send(
                            "WebAuthn.addVirtualAuthenticator",
                            {
                                "options": {
                                    "protocol": "ctap2",
                                    "transport": "internal",
                                    "hasResidentKey": True,
                                    "hasUserVerification": True,
                                    "isUserVerified": True,
                                    "automaticPresenceSimulation": True,
                                }
                            },
                        )
                        page.get_by_role("button", name="Account options").click()
                        page.get_by_role("button", name="Settings", exact=True).click()
                        page.get_by_role("button", name="Add a passkey", exact=True).click()
                        page.get_by_text(
                            "Passkey added. You can use it on your next sign-in."
                        ).wait_for()
                        page.get_by_role("button", name="Close settings").click()
                        page.get_by_role("button", name="Account options").click()
                        page.get_by_role("button", name="Sign out").click()
                        page.get_by_role("button", name="Sign in with a passkey").click()
                        page.get_by_role("heading", name="Artifacts", exact=True).wait_for()
                    if scenario == "standard":
                        copy = store.copy("independent-task", artifact["id"], 1)
                        page.goto(artifact["details_url"])
                        page.set_viewport_size({"width": 320, "height": 844})
                        page.get_by_role("button", name="Artifact actions").click()
                        page.get_by_role("button", name="Archive artifact", exact=True).click()
                        revive = page.get_by_role("button", name="Revive artifact", exact=True)
                        revive.wait_for()
                        assert revive.evaluate("e => e === document.activeElement")
                        assert store.describe(artifact["id"])["state"] == "archived"
                        page.get_by_role("button", name="Artifact actions").click()
                        assert not page.get_by_role("button", name="Archive artifact").count()
                        page.keyboard.press("Escape")
                        revive.click()
                        page.get_by_role("link", name="Open artifact", exact=True).wait_for()
                        assert store.content(artifact["id"], 1, "index.html") == html.encode()
                        page.get_by_role("button", name="Artifact actions").click()
                        page.get_by_role("button", name="Archive artifact", exact=True).click()
                        revive.wait_for()

                        def deletion_prompt():
                            page.get_by_role("button", name="Artifact actions").click()
                            page.get_by_role("button", name="Delete artifact", exact=True).click()
                            prompt = page.get_by_role("dialog", name="Delete artifact?", exact=True)
                            prompt.wait_for()
                            assert prompt.get_by_text(artifact["title"], exact=True).is_visible()
                            return prompt

                        prompt = deletion_prompt()
                        cancel = prompt.get_by_role("button", name="Cancel", exact=True)
                        assert cancel.evaluate("e => e === document.activeElement")
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                        page.keyboard.press("Escape")
                        prompt.wait_for(state="hidden")
                        assert page.get_by_role("button", name="Artifact actions").evaluate(
                            "e => e === document.activeElement"
                        )
                        prompt = deletion_prompt()
                        prompt.get_by_role("button", name="Cancel", exact=True).click()
                        assert store.describe(artifact["id"])["state"] == "archived"
                        prompt = deletion_prompt()
                        page.context.request.post(
                            settings.origin + "/api/auth/logout",
                            headers={"Origin": settings.origin},
                        )
                        prompt.get_by_role("button", name="Delete permanently", exact=True).click()
                        prompt.get_by_role("alert").wait_for(state="visible")
                        assert prompt.get_by_role("button", name="Delete permanently").is_enabled()
                        assert store.describe(artifact["id"])["state"] == "archived"
                        prompt.get_by_role("button", name="Cancel", exact=True).click()
                        page.reload()
                        page.get_by_text("Can’t use a passkey?").click()
                        page.get_by_label("Recovery password", exact=True).fill(
                            "temporary-browser-password"
                        )
                        page.get_by_role("button", name="Sign in with password").click()
                        prompt = deletion_prompt()
                        with store.transaction():
                            prompt.get_by_role(
                                "button", name="Delete permanently", exact=True
                            ).click()
                            assert prompt.get_by_role(
                                "button", name="Cancel", exact=True
                            ).is_disabled()
                            assert prompt.get_by_role(
                                "button", name="Close deletion confirmation"
                            ).is_disabled()
                            page.keyboard.press("Escape")
                            assert prompt.is_visible()
                        page.get_by_text("This artifact was deleted.", exact=False).wait_for()
                        assert page.url == artifact["details_url"]
                        assert store.describe(artifact["id"])["state"] == "deleted"
                        assert not page.get_by_role("button", name="Revive artifact").count()
                        page.get_by_role("button", name="Artifact actions").click()
                        assert not page.get_by_role(
                            "button", name="Delete artifact", exact=True
                        ).count()
                        assert store.content(copy["id"], 1, "index.html") == html.encode()
                    browser.close()
            finally:
                process.terminate()
                process.wait(timeout=5)
