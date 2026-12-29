import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from artiport.config import Settings
from artiport.server import create_app
from artiport.viewer_key import CHALLENGE_PATH, VERIFY_PATH, message, public_hex


@pytest.fixture
def service(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app, base_url=app.state.store.settings.origin) as client:
        yield client, app.state.store, app.state.auth


def publish(store, title="Report"):
    import io
    import zipfile

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("index.html", "<h1>Visible report</h1>")
    return store.publish("task-one", output.getvalue(), title)


def sign_in(client, key, origin=None, artifact=None):
    """Signs like the CLI does: no Origin header, no cookie, no token."""
    challenge = client.post(CHALLENGE_PATH).json()
    signature = key.sign(
        message(origin or str(client.base_url).rstrip("/"), challenge["challenge"])
    )
    return client.post(
        VERIFY_PATH,
        json={
            "challenge_id": challenge["challenge_id"],
            "public_key": public_hex(key),
            "signature": signature.hex(),
            "artifact": artifact,
        },
    )


def test_enrolled_key_views_artifacts_without_changing_or_renewing_them(service):
    client, store, auth = service
    artifact = publish(store)
    key = Ed25519PrivateKey.generate()
    auth.add_key(public_hex(key), "laptop")
    last_used = store.describe(artifact["id"])["last_used"]
    store.clock = lambda: last_used + 100
    issued = sign_in(client, key, artifact=artifact["id"])
    assert issued.status_code == 200, issued.text

    entered = client.get(issued.json()["url"], follow_redirects=False)
    assert entered.headers["location"] == f"/a/{artifact['id']}/open"
    assert client.get("/api/auth/status").json()["readonly"] is True
    headers = {"Origin": str(client.base_url).rstrip("/")}
    opened = client.post(f"/api/artifacts/{artifact['id']}/open", headers=headers)
    assert b"Visible report" in client.get(opened.json()["view_url"]).content
    assert store.describe(artifact["id"])["last_used"] == last_used

    path = f"/api/artifacts/{artifact['id']}"
    for method, url, body in (
        ("POST", f"{path}/archive", None),
        ("POST", f"{path}/copy", {}),
        ("DELETE", path, None),
        ("POST", "/api/tokens", {"owner": "escalated", "scope": "write"}),
        ("POST", "/api/auth/passkey/register/options", None),
    ):
        response = client.request(method, url, json=body, headers=headers)
        assert response.status_code in {401, 403}, (method, url)
    assert store.describe(artifact["id"])["state"] == "active"


def test_login_link_works_once_and_removing_the_key_ends_its_sessions(service):
    client, store, auth = service
    artifact = publish(store)
    key = Ed25519PrivateKey.generate()
    public = public_hex(key)
    auth.add_key(public, "laptop")
    url = sign_in(client, key).json()["url"]
    assert client.get(url, follow_redirects=False).status_code == 303
    assert client.get(url, follow_redirects=False).status_code == 401
    opened = client.post(
        f"/api/artifacts/{artifact['id']}/open",
        headers={"Origin": str(client.base_url).rstrip("/")},
    ).json()

    auth.remove_key(public)

    assert client.get("/api/artifacts").status_code == 401
    assert client.get(opened["view_url"]).status_code == 401
    assert sign_in(client, key).status_code == 401


def test_unknown_keys_and_signatures_for_another_portal_are_rejected(service):
    client, store, auth = service
    enrolled = Ed25519PrivateKey.generate()
    auth.add_key(public_hex(enrolled), "laptop")
    assert sign_in(client, Ed25519PrivateKey.generate()).status_code == 401
    assert sign_in(client, enrolled, origin="https://other.example").status_code == 401
    assert client.get("/api/artifacts").status_code == 401
