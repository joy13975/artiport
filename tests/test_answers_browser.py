import io
import zipfile
from pathlib import Path

import pytest
from conftest import PORTAL_PASSWORD
from playwright.sync_api import expect, sync_playwright

from artiport.answers import Answers

WEB = Path(__file__).parents[1] / "src/artiport/web"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def ask(portal, script=""):
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("index.html", (WEB / "questions.html").read_text() + script)
        archive.writestr("artiport.css", (WEB / "artifact.css").read_bytes())
    return portal.publish("asker", package.getvalue(), "Release", reply_to="codex:asker")


def launch(playwright, engine):
    chrome = {"executable_path": str(CHROME)} if engine == "chromium" and CHROME.exists() else {}
    return getattr(playwright, engine).launch(**chrome)


def window(browser, artifact):
    page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
    page.set_default_timeout(4000)
    page.goto(artifact["url"])
    page.get_by_text("Can’t use a passkey?").click()
    page.get_by_label("Recovery password", exact=True).fill(PORTAL_PASSWORD)
    page.get_by_role("button", name="Sign in with password").click()
    questions = page.frame_locator("iframe")
    return (
        page,
        questions.get_by_role("group", name="How often should a failed upload retry?"),
        questions.get_by_role("group", name="Which old exports may I delete?"),
    )


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_person_answers_the_template_page_one_by_one_and_all_at_once(portal, engine):
    artifact = ask(portal)
    answers = Answers(portal)

    def received():
        items = answers.listing(artifact["id"])["items"]
        return [
            {answer["id"]: (answer["choices"], answer["notes"]) for answer in item["answers"]}
            for item in items
        ]

    with sync_playwright() as playwright:
        browser = launch(playwright, engine)
        expect.set_options(timeout=4000)
        page, retry, exports = window(browser, artifact)
        bar = page.get_by_role("region", name="Your answers")
        send_all = bar.get_by_role("button", name="Send")
        dialog = page.get_by_role("dialog")
        expect(bar).to_contain_text("0 of 2 answered")
        expect(send_all).to_be_disabled()

        retry.get_by_label("3 times").check()
        exports.get_by_label("2024").check()
        exports.get_by_label("Or in your own words").fill("Keep 2025\nuntil March")
        page.get_by_role("button", name="Dismiss Artiport bar").click()
        page.reload()
        expect(bar).to_contain_text("2 of 2 answered")
        notes = exports.get_by_label("Or in your own words")
        expect(notes).to_have_value("Keep 2025\nuntil March")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert send_all.bounding_box()["height"] >= 44

        # Leaving a text field redraws the bar while the button is being pressed.
        notes.fill("Keep 2025\nuntil April")
        send_all.click()
        expect(bar).to_contain_text("Delivering")
        both = {
            "retry-limit": (["3 times (recommended)"], ""),
            "old-exports": (["2024 (1.2 GB)"], "Keep 2025\nuntil April"),
        }
        assert received() == [both]
        expect(send_all).to_be_disabled()
        bar.get_by_role("button", name="View what was sent").click()
        assert dialog.locator("pre").inner_text() == answers.pending()[0]["text"]
        page.keyboard.press("Escape")

        retry.get_by_label("10 times").check()
        retry.get_by_role("button", name="Undo the change").click()
        expect(retry.get_by_label("3 times")).to_be_checked()
        expect(send_all).to_be_disabled()
        retry.get_by_label("10 times").check()
        exports.get_by_label("2025").check()
        retry.get_by_role("button", name="Send the change").click()
        expect(retry.get_by_role("button", name="Sent")).to_be_disabled()
        assert received() == [both, {"retry-limit": (["10 times"], "")}]
        for number in (1, 2):
            answers.settle(artifact["id"], number, None)
        expect(bar).to_contain_text("Your agent has it")
        expect(exports.get_by_role("button", name="Send the change")).to_be_enabled()

        page.evaluate("localStorage.clear()")
        page.reload()
        expect(retry.get_by_label("10 times")).to_be_checked()
        expect(send_all).to_be_disabled()
        browser.close()


def test_a_second_window_and_a_lost_reply_never_repeat_an_answer(portal):
    artifact = ask(portal)
    answers = Answers(portal)

    def received():
        return [
            {answer["id"]: answer["choices"] for answer in item["answers"]}
            for item in answers.listing(artifact["id"])["items"]
        ]

    def lose_the_reply(route):
        route.fetch()
        route.abort()

    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        expect.set_options(timeout=4000)
        (phone, phone_retry, phone_exports) = window(browser, artifact)
        (mac, mac_retry, mac_exports) = window(browser, artifact)
        phone_send, mac_send = (
            page.get_by_role("region", name="Your answers").get_by_role("button", name="Send")
            for page in (phone, mac)
        )
        expect(mac_send).to_be_disabled()

        phone_retry.get_by_label("3 times").check()
        phone_send.click()
        expect(phone_retry.get_by_role("button", name="Sent")).to_be_visible()
        first = [{"retry-limit": ["3 times (recommended)"]}]
        assert received() == first
        assert "old-exports" not in answers.pending()[0]["text"]

        mac_retry.get_by_label("3 times").check()
        mac_exports.get_by_label("2024").check()
        mac_send.click()
        expect(mac_exports.get_by_role("button", name="Sent")).to_be_visible()
        second = [*first, {"old-exports": ["2024 (1.2 GB)"]}]
        assert received() == second

        mac_retry.get_by_label("10 times").check()
        mac.route("**/answers", lose_the_reply, times=1)
        mac_retry.get_by_role("button", name="Send the change").click()
        expect(mac_retry.get_by_role("alert")).to_be_visible()
        mac_retry.get_by_role("button", name="Send the change").click()
        expect(mac_retry.get_by_role("button", name="Sent")).to_be_visible()
        expect(mac_retry.get_by_role("alert")).to_be_hidden()
        assert received() == [*second, {"retry-limit": ["10 times"]}]

        phone.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(phone_retry.get_by_label("10 times")).to_be_checked()
        expect(phone_exports.get_by_label("2024")).to_be_checked()
        expect(phone_send).to_be_disabled()
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_a_page_script_cannot_send_without_a_click(portal, engine):
    script = """<script>addEventListener("load", () => {
      document.querySelector("[value='3']").click();
      parent.postMessage({type:"artiport-send", id:"retry-limit"}, "*");
      setTimeout(() => new Image().src = "asked", 200);
    })</script>"""
    artifact = ask(portal, script)
    with sync_playwright() as playwright:
        browser = launch(playwright, engine)
        page, retry, _ = window(browser, artifact)
        # A Playwright locator counts as a click, so none may run before the script has asked.
        page.wait_for_event("request", lambda request: request.url.endswith("/asked"))
        expect(retry.get_by_label("3 times")).to_be_checked()
        expect(retry.get_by_role("alert")).to_be_visible()
        assert Answers(portal).pending() == []
        retry.get_by_role("button", name="Send this answer").click()
        expect(retry.get_by_role("button", name="Sent")).to_be_disabled()
        assert len(Answers(portal).pending()) == 1
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_person_attaches_files_and_pastes_an_image_into_an_answer(portal, engine):
    artifact = ask(portal)
    answers = Answers(portal)
    paste = """notes => {
      const data = new DataTransfer();
      data.items.add(new File([new Uint8Array(4)], 'image.png', {type: 'image/png'}));
      notes.focus();
      const options = {clipboardData: data, bubbles: true, cancelable: true};
      notes.dispatchEvent(new ClipboardEvent('paste', options));
    }"""
    with sync_playwright() as playwright:
        browser = launch(playwright, engine)
        expect.set_options(timeout=4000)
        page, retry, exports = window(browser, artifact)
        bar = page.get_by_role("region", name="Your answers")
        with page.expect_file_chooser() as chooser:
            retry.get_by_role("button", name="Attach files").click()
        chooser.value.set_files(
            [
                {"name": "log.txt", "mimeType": "text/plain", "buffer": b"41 of 44"},
                {"name": "wrong.txt", "mimeType": "text/plain", "buffer": b"oops"},
            ]
        )
        expect(retry.get_by_role("listitem")).to_have_count(2)
        retry.get_by_role("button", name="Remove wrong.txt").click()
        expect(retry.get_by_role("listitem")).to_have_count(1)
        expect(retry.get_by_role("listitem")).to_have_text(["log.txt×"])
        exports.get_by_label("Or in your own words").evaluate(paste)
        expect(exports.get_by_role("listitem")).to_have_text(["image.png×"])
        expect(bar).to_contain_text("2 of 2 answered")

        page.reload()
        expect(exports.get_by_role("listitem")).to_have_text(["image.png×"])
        expect(retry.get_by_role("listitem")).to_have_text(["log.txt×"])
        bar.get_by_role("button", name="Send all 2 answers").click()
        expect(retry.get_by_role("button", name="Sent")).to_be_disabled()
        [sent] = answers.listing(artifact["id"])["items"]
        files = {
            answer["id"]: [file["name"] for file in answer["files"]] for answer in sent["answers"]
        }
        assert files == {"retry-limit": ["log.txt"], "old-exports": ["image.png"]}
        assert "image.png" in sent["text"] and f"{artifact['id']} 1" in sent["text"]
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_dragging_files_over_the_page_shows_where_they_can_be_dropped(portal, engine):
    drag = """(notes, type) => { const dataTransfer = new DataTransfer();
      dataTransfer.items.add(new File(['41 of 44'], 'log.txt'));
      notes.dispatchEvent(new DragEvent(type, {dataTransfer, bubbles: true, cancelable: true}));
    }"""
    with sync_playwright() as playwright:
        browser = launch(playwright, engine)
        page, retry, exports = window(browser, ask(portal))
        notes = exports.get_by_label("Or in your own words")
        expect(exports.get_by_role("button", name="Attach files")).to_be_visible()

        def outlines():
            return [
                group.evaluate("g => getComputedStyle(g).outlineStyle")
                for group in (exports, retry)
            ]

        notes.evaluate(drag, "dragover")
        assert outlines() == ["solid", "dashed"]
        notes.evaluate(drag, "drop")
        expect(exports.get_by_role("listitem")).to_have_count(1)
        assert outlines() == ["none", "none"]
        notes.evaluate(drag, "dragover")
        page.wait_for_timeout(1000)
        assert outlines() == ["none", "none"]
        browser.close()
