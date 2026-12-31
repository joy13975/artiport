import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from artiport.auth import Auth, digest
from artiport.config import Settings
from artiport.server import create_app

PASSWORD = "test-recovery-password-123"
QUESTION = (
    '<fieldset data-question="{id}"><legend>Ship {id}?</legend>'
    '<label><input type="radio" name="{id}" value="yes"> Yes, ship it</label>'
    '<label>Notes <textarea name="{id}-notes"></textarea></label></fieldset>'
)


def form(*ids):
    questions = "".join(QUESTION.format(id=item) for item in ids)
    return f"<form data-artiport-answers>{questions}</form>"


@pytest.fixture
def service(tmp_path):
    app = create_app(Settings(tmp_path, max_attachment=1000))
    app.state.auth.initialize(PASSWORD)
    store = app.state.store
    store.now = 1000.0
    store.clock = lambda: store.now
    with TestClient(app, base_url=store.settings.origin) as client:
        yield (
            client,
            {
                scope: {"Authorization": f"Bearer {store.token('task', scope)}"}
                for scope in ("write", "read", "relay")
            },
        )


def publish(client, headers, body, **params):
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("index.html", body)
    return client.post(
        "/api/artifacts",
        params={"title": "Release questions", **params},
        content=package.getvalue(),
        headers=headers,
    )


def sign_in(client):
    origin = {"Origin": client.app.state.store.settings.origin}
    client.post("/api/auth/password", json={"password": PASSWORD}, headers=origin)
    return origin


def submit(client, headers, artifact, text, expected=0, files=()):
    answer = {
        "id": "api",
        "question": "Ship api?",
        "choices": ["Yes, ship it"],
        "notes": "",
        "fields": {"api": ["yes"]},
        "files": [{"id": item} for item in files],
    }
    return client.post(
        f"/api/artifacts/{artifact}/answers",
        json={"revision": 1, "expected": expected, "text": text, "answers": [answer]},
        headers=headers,
    )


def pending(client, headers):
    response = client.get("/api/answers/pending", headers=headers)
    return [(item["reply_to"], item["number"], item["text"]) for item in response.json()["items"]]


def settle(client, headers, artifact, number, error=None):
    return client.post(
        f"/api/artifacts/{artifact}/answers/{number}/delivery",
        json={"error": error},
        headers=headers,
    )


def test_only_the_signed_in_person_can_answer(service):
    client, tokens = service
    artifact = publish(client, tokens["write"], form("api"), reply_to="codex:one").json()["id"]
    for headers in tokens.values():
        assert submit(client, headers, artifact, "Forged").status_code == 401
    store = client.app.state.store
    with store.transaction() as db:
        db.execute(
            "INSERT INTO viewer_sessions VALUES (?,?,?)", (digest("agent"), "key", store.now + 100)
        )
    origin = {"Origin": store.settings.origin}
    client.cookies.set(Auth.viewer_cookie, "agent")
    assert client.get("/api/artifacts").status_code == 200
    assert submit(client, origin, artifact, "Forged").status_code == 401
    assert pending(client, tokens["relay"]) == []

    sign_in(client)
    assert submit(client, origin, artifact, "Yes").status_code == 200
    assert pending(client, tokens["relay"]) == [("codex:one", 1, "Yes")]
    for scope in ("write", "read"):
        assert client.get("/api/answers/pending", headers=tokens[scope]).status_code == 403
        assert settle(client, tokens[scope], artifact, 1).status_code == 403


def test_answers_arrive_in_order_and_survive_an_unreachable_session(service):
    client, tokens = service
    relay = tokens["relay"]
    artifact = publish(client, tokens["write"], form("api"), reply_to="claude:old").json()["id"]
    human = sign_in(client)
    submit(client, human, artifact, "Yes")
    settle(client, relay, artifact, 1, "session is not open")
    assert pending(client, relay) == []
    listed = client.get(f"/api/artifacts/{artifact}/answers", headers=tokens["write"]).json()
    assert listed["items"][0]["error"] == "session is not open"

    submit(client, human, artifact, "Changed my mind: no", expected=1)
    assert pending(client, relay) == [("claude:old", 1, "Yes")]
    publish(
        client,
        tokens["write"],
        form("api", "web"),
        artifact_id=artifact,
        expected=1,
        reply_to="claude:successor",
    )
    settle(client, relay, artifact, 1)
    assert pending(client, relay) == [("claude:successor", 2, "Changed my mind: no")]
    settle(client, relay, artifact, 2, "session is not open")
    client.app.state.store.now += 3600
    assert [number for _, number, _ in pending(client, relay)] == [2]
    settle(client, relay, artifact, 2)
    assert pending(client, relay) == []


def test_revision_keeps_the_address_while_a_copy_and_deletion_drop_it(service):
    client, tokens = service
    write = tokens["write"]
    artifact = publish(client, write, form("api"), reply_to="codex:one").json()["id"]
    submit(client, sign_in(client), artifact, "Yes")
    revised = publish(client, write, form("web"), artifact_id=artifact, expected=1).json()
    assert revised["reply_to"] == "codex:one"
    copied = client.post(f"/api/artifacts/{artifact}/copy", json={}, headers=write).json()
    assert copied["reply_to"] is None
    answers = client.get(f"/api/artifacts/{copied['id']}/answers", headers=write).json()
    assert answers["items"] == []
    client.delete(f"/api/artifacts/{artifact}", headers=write)
    assert pending(client, tokens["relay"]) == []


@pytest.mark.parametrize(
    "body",
    [
        "<form data-artiport-answers><p>No questions</p></form>",
        QUESTION.format(id="outside-the-form"),
        form("same", "same"),
        form("has space"),
        form("api").replace("<legend>Ship api?</legend>", ""),
        form("api").replace(' value="yes"', ""),
        form("api").replace(' name="api-notes"', ""),
        form("api").replace(' value="yes"', ' value="yes" checked'),
        form("api").replace("<textarea", '<input type="file" name="shot"><textarea'),
        '<form data-artiport-answers><fieldset data-question="api"><legend>Ship?</legend>'
        "</fieldset></form>",
    ],
)
def test_publish_rejects_a_question_form_that_could_not_be_answered(service, body):
    client, tokens = service
    assert publish(client, tokens["write"], body, reply_to="codex:one").status_code == 400
    assert client.get("/api/artifacts", headers=tokens["read"]).json()["total"] == 0


def test_questions_need_an_address_and_stray_answer_fields_are_reported(service):
    client, tokens = service
    write = tokens["write"]
    assert publish(client, write, form("api")).status_code == 400
    assert publish(client, write, form("api"), reply_to="two words").status_code == 400
    assert "warnings" not in publish(client, write, form("api"), reply_to="codex:one").json()
    mock = '<textarea name="own"></textarea><input type="search" name="q">'
    assert len(publish(client, write, mock).json()["warnings"]) == 1


def attach(client, headers, artifact, name, body, kind="image/png"):
    return client.post(
        f"/api/artifacts/{artifact}/attachments",
        params={"name": name},
        content=body,
        headers={**headers, "Content-Type": kind},
    )


def test_files_go_with_the_answer_and_only_the_person_can_attach_them(service):
    client, tokens = service
    artifact = publish(client, tokens["write"], form("api"), reply_to="codex:one").json()["id"]
    for headers in tokens.values():
        assert attach(client, headers, artifact, "shot.png", b"png").status_code == 401
    human = sign_in(client)
    shot = attach(client, human, artifact, "../../shot\n.png", b"png").json()
    assert {key: shot[key] for key in ("name", "type", "size")} == {
        "name": "shot_.png",
        "type": "image/png",
        "size": 3,
    }
    assert attach(client, human, artifact, "big.bin", b"x" * 1001).status_code == 413
    assert submit(client, human, artifact, "Yes", files=["0" * 32]).status_code == 400
    assert submit(client, human, artifact, "Yes", files=[shot["id"]]).status_code == 200

    listed = client.get(f"/api/artifacts/{artifact}/answers", headers=tokens["read"]).json()
    assert listed["items"][0]["answers"][0]["files"] == [shot]
    saved = client.get(
        f"/api/artifacts/{artifact}/attachments/{shot['id']}", headers=tokens["read"]
    )
    assert saved.content == b"png"
    assert saved.headers["content-type"] == "application/octet-stream"
    assert saved.headers["content-disposition"].startswith("attachment")
    other = publish(client, tokens["write"], form("api"), reply_to="codex:two").json()["id"]
    assert submit(client, human, other, "Yes", files=[shot["id"]]).status_code == 400
    # A page script can attach files without a click, so what waits unsent is bounded.
    for _ in range(8):
        assert attach(client, human, artifact, "part", b"x" * 1000).status_code == 200
    assert attach(client, human, artifact, "part", b"x").status_code == 413


def test_unsent_files_expire_and_deleting_the_artifact_removes_every_file(service):
    client, tokens = service
    store = client.app.state.store
    artifact = publish(client, tokens["write"], form("api"), reply_to="codex:one").json()["id"]
    human = sign_in(client)
    sent, unsent = (attach(client, human, artifact, name, b"png").json() for name in "ab")
    submit(client, human, artifact, "Yes", files=[sent["id"]])
    store.now += 8 * 86400
    store.open(artifact)
    store.gc()
    path = f"/api/artifacts/{artifact}/attachments/"
    assert client.get(path + sent["id"], headers=tokens["read"]).status_code == 200
    assert client.get(path + unsent["id"], headers=tokens["read"]).status_code == 404
    human = sign_in(client)
    assert submit(client, human, artifact, "B", 1, files=[unsent["id"]]).status_code == 400
    client.delete(f"/api/artifacts/{artifact}", headers=tokens["write"])
    assert client.get(path + sent["id"], headers=tokens["read"]).status_code == 404
    assert not any((store.root / "attachments").iterdir())
