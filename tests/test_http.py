import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from artiport.config import Settings
from artiport.server import create_app


@pytest.fixture
def service(tmp_path, renderer):
    app = create_app(Settings(tmp_path, renderer_url=renderer))
    app.state.auth.initialize("test-recovery-password-123")
    token = app.state.store.token("task-one")
    with TestClient(app, base_url=app.state.store.settings.origin) as client:
        yield client, token


def upload(client, token, body="<h1>Visible report</h1>", *, assets=None, **params):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("index.html", body)
        for path, data in (assets or {}).items():
            archive.writestr(path, data)
        archive.writestr("assets/data.json", '{"total":42}')
    return client.post(
        "/api/artifacts",
        params={"title": "Report", **params},
        content=output.getvalue(),
        headers={"Authorization": f"Bearer {token}"},
    )


def login(client):
    return client.post(
        "/api/auth/password",
        json={"password": "test-recovery-password-123"},
        headers={"Origin": str(client.base_url).rstrip("/")},
    )


def test_open_selects_packaged_path_and_rejects_missing_paths_without_renewing_retention(service):
    client, token = service
    artifact = upload(client, token).json()
    login(client)
    endpoint = f"/api/artifacts/{artifact['id']}/open"
    headers = {"Origin": str(client.base_url).rstrip("/")}
    opened = client.post(endpoint, params={"path": "assets/data.json"}, headers=headers)
    assert opened.status_code == 200
    assert client.get(opened.json()["view_url"]).json() == {"total": 42}
    store = client.app.state.store
    last_used = store.describe(artifact["id"])["last_used"]
    store.clock = lambda: last_used + 100
    for path in ("missing.html", "../index.html", "/index.html", "https://example.org/"):
        assert client.post(endpoint, params={"path": path}, headers=headers).status_code == 404
    assert store.describe(artifact["id"])["last_used"] == last_used


@pytest.mark.parametrize(
    "portal,content",
    [
        ("https://example.org", "https://EXAMPLE.org"),
        ("https://example.org", "https://example.org:443"),
        ("http://example.org", "http://example.org:80"),
    ],
)
def test_portal_rejects_browser_equivalent_content_origins(tmp_path, portal, content):
    with pytest.raises(ValueError):
        create_app(Settings(tmp_path, origin=portal, content_origin=content))


def test_private_content_requires_login_and_download_preserves_packaged_files(service):
    client, token = service
    artifact = upload(client, token).json()
    assert client.get("/api/artifacts").status_code == 401
    assert login(client).status_code == 200
    opened = client.post(
        f"/api/artifacts/{artifact['id']}/open",
        headers={"Origin": str(client.base_url).rstrip("/")},
    ).json()
    view = client.get(opened["view_url"])
    assert view.status_code == 200 and b"Visible report" in view.content
    assert client.get(opened["view_url"].replace("index.html", "assets/data.json")).json() == {
        "total": 42
    }
    assert client.get("http://localhost:8766/api/artifacts").status_code == 404
    assert (
        client.get(opened["view_url"].replace("localhost:8766", "localhost:8765")).status_code
        == 404
    )
    download = client.get(f"/api/artifacts/{artifact['id']}/download")
    with zipfile.ZipFile(io.BytesIO(download.content)) as package:
        assert package.read("assets/data.json") == b'{"total":42}'
    store = client.app.state.store
    clock = store.clock
    store.clock = lambda: artifact["last_used"] + 181 * 86400
    store.gc()
    assert (
        client.get(
            f"/api/artifacts/{artifact['id']}/download",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code
        == 410
    )
    store.clock = clock
    client.post("/api/auth/logout", headers={"Origin": str(client.base_url).rstrip("/")})
    assert client.get(opened["view_url"]).status_code == 401


def test_media_can_be_probed_and_seeked_only_while_the_view_is_valid(service):
    client, token = service
    track = b"fLaC012345"
    clip = b"0123456789"
    artifact = upload(client, token, assets={"take.FLAC": track, "film.mp4": clip}).json()
    login(client)
    headers = {"Origin": str(client.base_url).rstrip("/")}
    base = client.post(f"/api/artifacts/{artifact['id']}/open", headers=headers).json()[
        "package_url"
    ]

    probe = client.get(base + "take.FLAC", headers={"Range": "bytes=0-1"})
    assert probe.status_code == 206 and probe.content == track[:2]
    assert probe.headers["content-type"] == "audio/flac"
    assert probe.headers["content-range"] == "bytes 0-1/10"
    assert probe.headers["access-control-allow-origin"] == "*"
    exposed = probe.headers.get("access-control-expose-headers", "")
    assert {"content-range", "accept-ranges"} <= {h.strip().lower() for h in exposed.split(",")}
    assert client.get(base + "take.FLAC").content == track
    info = client.head(base + "film.mp4")
    assert info.status_code == 200 and not info.content
    assert info.headers["content-type"] == "video/mp4"
    assert info.headers["accept-ranges"] == "bytes"
    assert info.headers["content-length"] == "10"
    for selection in ("7-", "-3"):
        end = client.get(base + "film.mp4", headers={"Range": f"bytes={selection}"})
        assert end.status_code == 206 and end.content == clip[-3:]
        assert end.headers["content-range"] == "bytes 7-9/10"
    past_end = client.get(base + "film.mp4", headers={"Range": "bytes=10-"})
    assert past_end.status_code == 416
    assert past_end.headers["content-range"] == "bytes */10"
    client.post("/api/auth/logout", headers=headers)
    assert client.get(base + "film.mp4", headers={"Range": "bytes=0-1"}).status_code == 401


def test_readonly_and_cross_task_mutations_are_rejected_but_copy_is_independent(service):
    client, token = service
    artifact = upload(client, token).json()
    reader = client.app.state.store.token("indexer", "read")
    headers = {"Authorization": f"Bearer {reader}"}
    assert client.get("/api/sync", headers=headers).status_code == 200
    assert (
        client.post(f"/api/artifacts/{artifact['id']}/revive", headers=headers).status_code == 403
    )
    second = client.app.state.store.token("task-two")
    assert (
        upload(client, second, "forbidden", artifact_id=artifact["id"], expected=1).status_code
        == 403
    )
    for revision in (2**63, 10**100):
        assert (
            client.post(
                f"/api/artifacts/{artifact['id']}/copy",
                json={"revision": revision},
                headers={"Authorization": f"Bearer {second}"},
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/artifacts/{artifact['id']}/download",
                params={"revision": revision},
                headers={"Authorization": f"Bearer {second}"},
            ).status_code
            == 404
        )
    copied = client.post(
        f"/api/artifacts/{artifact['id']}/copy",
        json={"revision": 1},
        headers={"Authorization": f"Bearer {second}"},
    ).json()
    assert copied["owner"] == "task-two" and copied["parent_id"] == artifact["id"]
    assert (
        upload(client, second, "my copy", artifact_id=copied["id"], expected=1).status_code == 200
    )


def test_archive_and_delete_require_ownership_and_publish_deletion_events(service):
    client, token = service
    store = client.app.state.store
    other = store.token("other-task")
    reader = store.token("indexer", "read")
    for action, method in (("archive", client.post), ("", client.delete)):
        artifact = upload(client, token).json()
        path = f"/api/artifacts/{artifact['id']}" + (f"/{action}" if action else "")
        for rejected in (other, reader):
            assert method(path, headers={"Authorization": f"Bearer {rejected}"}).status_code == 403
        assert store.describe(artifact["id"])["state"] == "active"
        allowed = method(path, headers={"Authorization": f"Bearer {token}"})
        assert allowed.status_code == 200
        assert allowed.json()["state"] == ("archived" if action else "deleted")
        assert (
            client.get(
                f"/api/artifacts/{artifact['id']}/download",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code
            == 410
        )
        if action:
            assert (
                client.post(
                    f"/api/artifacts/{artifact['id']}/revive",
                    headers={"Authorization": f"Bearer {token}"},
                ).status_code
                == 200
            )
        else:
            feed = client.get("/api/sync", headers={"Authorization": f"Bearer {reader}"}).json()
            assert any(
                event["artifact"]["id"] == artifact["id"]
                and event["artifact"]["state"] == "deleted"
                for event in feed["items"]
            )


def test_password_fallback_is_explicit_and_passkey_challenges_cannot_be_replayed(service):
    client, _ = service
    assert client.post("/api/auth/password", json={"password": "wrong"}).status_code == 403
    origin = {"Origin": str(client.base_url).rstrip("/")}
    challenge = client.post("/api/auth/passkey/options", headers=origin).json()
    for _ in range(2):
        response = client.post(
            "/api/auth/passkey/verify",
            headers=origin,
            json={"challenge_id": challenge["challenge_id"], "credential": {"rawId": "eA"}},
        )
        assert response.status_code in {400, 401}
    assert client.get("/api/auth/status").json()["authenticated"] is False
    assert login(client).status_code == 200


@pytest.mark.parametrize("origin", ["https://reports.example.org", "https://artifacts.example.net"])
def test_passkey_account_is_identified_by_the_configured_host(tmp_path, origin):
    app = create_app(Settings(tmp_path, origin=origin))
    app.state.auth.initialize("test-recovery-password-123")
    with TestClient(app, base_url=origin) as client:
        assert login(client).status_code == 200
        response = client.post("/api/auth/passkey/register/options", headers={"Origin": origin})
        assert response.status_code == 200
        options = response.json()["publicKey"]
        assert options["user"]["name"] == urlparse(origin).hostname


def test_only_owner_or_human_can_renew_another_tasks_retention(service):
    client, token = service
    artifact = upload(client, token).json()
    store = client.app.state.store
    store.clock = lambda: artifact["last_used"] + 8 * 86400
    store.gc()
    other = store.token("other-task")
    endpoint = f"/api/artifacts/{artifact['id']}/revive"
    assert client.post(endpoint, headers={"Authorization": f"Bearer {other}"}).status_code == 403
    unchanged = store.describe(artifact["id"])
    assert unchanged["state"] == "dormant"
    assert unchanged["last_used"] == artifact["last_used"]
    assert client.post(endpoint, headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_tasks_cannot_obtain_the_browser_accounts_ownership(service):
    client, token = service
    original = upload(client, token).json()
    assert login(client).status_code == 200
    origin = {"Origin": str(client.base_url).rstrip("/")}
    copied = client.post(f"/api/artifacts/{original['id']}/copy", json={}, headers=origin).json()
    denied = client.post("/api/tokens", json={"owner": copied["owner"]}, headers=origin)
    assert denied.status_code == 400
    issued = client.post("/api/tokens", json={"owner": "independent-task"}, headers=origin)
    assert issued.status_code == 200
    assert (
        upload(client, issued.json()["token"], artifact_id=copied["id"], expected=1).status_code
        == 403
    )
    assert client.get(f"/api/artifacts/{copied['id']}").json()["latest"] == 1


def test_retrying_publish_does_not_duplicate_and_reusing_id_for_other_content_fails(service):
    client, token = service
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("index.html", "Original")
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "publish-1"}
    first = client.post("/api/artifacts?title=Original", headers=headers, content=output.getvalue())
    retried = client.post(
        "/api/artifacts?title=Original", headers=headers, content=output.getvalue()
    )
    assert first.json()["id"] == retried.json()["id"]
    changed = client.post(
        "/api/artifacts?title=Changed", headers=headers, content=output.getvalue()
    )
    assert changed.status_code == 409
    assert client.get("/api/artifacts", headers=headers).json()["total"] == 1


@pytest.mark.parametrize("author_margin", [None, 0, 20])
def test_pdf_has_paper_margins_and_preserves_author_page_rules(service, author_margin):
    client, token = service
    page_rule = (
        "" if author_margin is None else f"@page{{size:180mm 240mm;margin:{author_margin}mm}}"
    )
    artifact = upload(
        client,
        token,
        f"<style>{page_rule}body{{margin:0;font:12px monospace}}</style>"
        '<div>Left edge</div><div style="text-align:right">R</div>'
        '<div style="position:fixed;bottom:0">Bottom edge</div>',
    ).json()
    response = client.get(
        f"/api/artifacts/{artifact['id']}/pdf",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text[:500] if response.status_code != 200 else ""
    pdf = PdfReader(io.BytesIO(response.content))
    assert len(pdf.pages) == 1
    page = pdf.pages[0]
    positions = {}

    def position(text, cm, tm, font, size):
        if text.strip():
            positions[text.strip()] = (
                tm[4] * cm[0] + tm[5] * cm[2] + cm[4],
                tm[4] * cm[1] + tm[5] * cm[3] + cm[5],
            )

    page.extract_text(visitor_text=position)
    left, top = positions["Left edge"]
    edges = (
        left,
        float(page.mediabox.height) - top,
        float(page.mediabox.width) - positions["R"][0],
        positions["Bottom edge"][1],
    )
    if author_margin is None:
        assert min(edges) >= 24
        assert max(edges) <= 60
    else:
        assert left == pytest.approx(author_margin * 72 / 25.4, abs=1)
        assert all(
            author_margin * 72 / 25.4 - 1 <= edge <= author_margin * 72 / 25.4 + 12
            for edge in edges
        )
        assert float(page.mediabox.width) == pytest.approx(180 * 72 / 25.4, abs=1)
        assert float(page.mediabox.height) == pytest.approx(240 * 72 / 25.4, abs=1)


def test_pdf_exports_saved_revision_with_scripts_assets_and_print_styles(service):
    client, token = service
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(
            "report/index.html",
            '<link rel="stylesheet" href="../theme.css"><h1>Original report</h1>'
            '<p class="screen">Screen-only content</p><p class="print">Printed content</p>'
            '<div style="max-width:400px;overflow:auto"><table style="width:1800px"><tr>'
            "<td>First column</td><td>Middle column</td><td>Last column visible</td>"
            '</tr></table></div><pre style="width:400px;overflow:auto">'
            + "unbroken_code_"
            * 60
            + " code_end_visible</pre>"
            '<p id="data"></p><script type="module" src="../app.js"></script>',
        )
        archive.writestr(
            "theme.css",
            ".print{display:none}@media print{.print{display:block}.screen{display:none}}",
        )
        archive.writestr(
            "app.js",
            'const d=await(await fetch("../data.json")).json();'
            'document.querySelector("#data").textContent=d.message;',
        )
        archive.writestr("data.json", '{"message":"Packaged data rendered"}')
    artifact = client.post(
        "/api/artifacts?title=Original&entry=report/index.html",
        content=package.getvalue(),
        headers={"Authorization": f"Bearer {token}"},
    ).json()
    endpoint = f"/api/artifacts/{artifact['id']}/pdf?revision=1"
    assert client.get(endpoint).status_code == 401
    assert (
        upload(
            client, token, "<h1>Newer report</h1>", artifact_id=artifact["id"], expected=1
        ).json()["latest"]
        == 2
    )
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get(endpoint, headers=headers)
    assert response.status_code == 200, response.text[:500] if response.status_code != 200 else ""
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].endswith('-r1.pdf"')
    pdf = PdfReader(io.BytesIO(response.content))
    text = "".join(page.extract_text() for page in pdf.pages)
    assert "Original report" in text and "Packaged data rendered" in text
    assert "Printed content" in text and "Screen-only content" not in text
    assert "Last column visible" in text and "code_end_visible" in text
    assert "Newer report" not in text and "Manage artifact" not in text
    assert client.app.state.store.describe(artifact["id"])["last_used"] == artifact["last_used"]
    download = client.get(f"/api/artifacts/{artifact['id']}/download?revision=1", headers=headers)
    with zipfile.ZipFile(io.BytesIO(download.content)) as exported:
        with zipfile.ZipFile(io.BytesIO(package.getvalue())) as original:
            assert {name: exported.read(name) for name in exported.namelist()} == {
                name: original.read(name) for name in original.namelist()
            }
    store = client.app.state.store
    store.clock = lambda: artifact["last_used"] + 8 * 86400
    store.gc()
    assert client.get(endpoint, headers=headers).status_code == 410


@pytest.mark.parametrize(
    "html",
    ['<script src="missing.js"></script>', '<script>throw new Error("Broken report")</script>'],
)
def test_pdf_fails_clearly_when_the_report_cannot_render(service, html):
    client, token = service
    artifact = upload(client, token, html).json()
    response = client.get(
        f"/api/artifacts/{artifact['id']}/pdf",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/json"


def test_concurrent_pdf_exports_do_not_start_multiple_renderers(service):
    client, token = service
    artifact = upload(client, token).json()
    endpoint = f"/api/artifacts/{artifact['id']}/pdf"
    headers = {"Authorization": f"Bearer {token}"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.get(endpoint, headers=headers), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 503]


def test_export_snapshot_still_renders_after_source_is_collected(service, renderer):
    client, token = service
    artifact = upload(client, token).json()
    store = client.app.state.store
    revision, package = store.export_package(artifact["id"], 1)
    store.clock = lambda: artifact["last_used"] + 181 * 86400
    store.gc()
    assert store.describe(artifact["id"])["state"] == "deleted"
    response = httpx.post(
        renderer + "/pdf", params={"entry": revision["entry"]}, content=package, timeout=35
    )
    assert response.status_code == 200
    pdf = PdfReader(io.BytesIO(response.content))
    assert "Visible report" in "".join(page.extract_text() for page in pdf.pages)
