import json
import os
import subprocess
import sys
import time

import httpx
from conftest import PORTAL_PASSWORD

from artiport.auth import Auth

CLI = [sys.executable, "-m", "artiport.cli"]
DELIVER = """
import json, sys
item = json.load(sys.stdin)
if sys.argv[1] == "claude:closed":
    sys.exit("That session is not open")
with open(sys.argv[0] + ".log", "a") as log:
    log.write(json.dumps([sys.argv[1], item["text"]]) + "\\n")
"""


def test_relay_hands_answers_to_the_session_that_published_the_questions(portal, tmp_path):
    origin = portal.settings.origin
    script = tmp_path / "deliver.py"
    script.write_text(DELIVER)
    config = tmp_path / "client.json"
    config.write_text(
        json.dumps(
            {
                "url": origin,
                "token_command": [*CLI, "admin", "token"],
                "deliver_command": [sys.executable, str(script)],
                "address_command": [sys.executable, "-c", "print('codex:asking-session')"],
            }
        )
    )
    env = {
        **os.environ,
        "ARTIPORT_CONFIG": str(config),
        "ARTIPORT_DATA": str(portal.settings.data),
        "ARTIPORT_ORIGIN": origin,
        "ARTIPORT_CONTENT_ORIGIN": portal.settings.content_origin,
    }

    def run(session, *args):
        command = [*CLI, "--session", str(tmp_path / session), *args]
        done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    run("task.json", "connect", "--name", "questions")
    run("relay.json", "connect", "--name", "relay", "--scope", "relay")
    package = tmp_path / "dist"
    package.mkdir()
    (package / "index.html").write_text(
        '<form data-artiport-answers><fieldset data-question="ship"><legend>Ship?</legend>'
        '<textarea name="note"></textarea></fieldset></form>'
    )
    publish = ("publish", str(package), "--title", "Release")
    reached = run("task.json", *publish)["id"]
    closed = run("task.json", *publish, "--reply-to", "claude:closed")["id"]

    relay = subprocess.Popen([*CLI, "--session", str(tmp_path / "relay.json"), "relay"], env=env)
    try:
        token = Auth(portal).password(PORTAL_PASSWORD, "test")
        with httpx.Client(
            base_url=origin, cookies={Auth.cookie: token}, headers={"Origin": origin}
        ) as person:
            shot = person.post(
                f"/api/artifacts/{reached}/attachments",
                params={"name": "shot.png"},
                content=b"png bytes",
                headers={"Content-Type": "image/png"},
            ).json()
            for artifact, files in ((reached, [shot]), (closed, [])):
                answer = {"id": "ship", "question": "Ship?", "choices": [], "fields": {}}
                answer["files"] = files
                person.post(
                    f"/api/artifacts/{artifact}/answers",
                    json={
                        "revision": 1,
                        "expected": 0,
                        "text": "Yes\nnow",
                        "answers": [{**answer, "notes": ""}],
                    },
                ).raise_for_status()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            results = [run("task.json", "answers", item)["items"][0] for item in (reached, closed)]
            if results[0]["delivered"] and results[1]["error"]:
                break
    finally:
        relay.terminate()
        relay.wait(timeout=5)
    assert results[0]["error"] is None
    assert (results[1]["delivered"], results[1]["error"]) == (None, "That session is not open")
    log = (tmp_path / "deliver.py.log").read_text().splitlines()
    assert [json.loads(line) for line in log] == [["codex:asking-session", "Yes\nnow"]]

    saved = run("task.json", "attachments", reached, "1", "--to", str(tmp_path / "files"))
    [file] = saved["files"]
    assert (file["question"], file["name"], file["type"]) == ("ship", "shot.png", "image/png")
    assert open(file["path"], "rb").read() == b"png bytes"
    assert run("task.json", "attachments", closed, "1")["files"] == []
