import io
import zipfile
from pathlib import Path

import pytest
from conftest import PORTAL_PASSWORD
from playwright.sync_api import expect, sync_playwright

from artiport.answers import Answers

WEB = Path(__file__).parents[1] / "src/artiport/web"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_person_answers_the_template_page_one_by_one_and_all_at_once(portal, engine):
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("index.html", (WEB / "questions.html").read_bytes())
        archive.writestr("artiport.css", (WEB / "artifact.css").read_bytes())
    artifact = portal.publish("asker", package.getvalue(), "Release", reply_to="codex:asker")
    answers = Answers(portal)

    def received():
        items = answers.listing(artifact["id"])["items"]
        return [
            {answer["id"]: (answer["choices"], answer["notes"]) for answer in item["answers"]}
            for item in items
        ]

    with sync_playwright() as playwright:
        chrome = (
            {"executable_path": str(CHROME)} if engine == "chromium" and CHROME.exists() else {}
        )
        browser = getattr(playwright, engine).launch(**chrome)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(4000)
        expect.set_options(timeout=4000)
        page.goto(artifact["url"])
        page.get_by_text("Can’t use a passkey?").click()
        page.get_by_label("Recovery password", exact=True).fill(PORTAL_PASSWORD)
        page.get_by_role("button", name="Sign in with password").click()

        bar = page.get_by_role("region", name="Your answers")
        send_all = bar.get_by_role("button")
        questions = page.frame_locator("iframe")
        retry = questions.get_by_role("group", name="How often should a failed upload retry?")
        exports = questions.get_by_role("group", name="Which old exports may I delete?")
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
        shown = dialog.locator("pre").inner_text()
        page.keyboard.press("Enter")
        expect(dialog).to_be_hidden()
        assert received() == []
        send_all.click()
        dialog.get_by_role("button", name="Send", exact=True).click()
        expect(bar).to_contain_text("Delivering")
        both = {
            "retry-limit": (["3 times (recommended)"], ""),
            "old-exports": (["2024 (1.2 GB)"], "Keep 2025\nuntil April"),
        }
        assert received() == [both]
        assert answers.pending()[0]["text"] == shown
        expect(send_all).to_be_disabled()

        retry.get_by_label("10 times").check()
        retry.get_by_role("button", name="Undo the change").click()
        expect(retry.get_by_label("3 times")).to_be_checked()
        expect(send_all).to_be_disabled()
        retry.get_by_label("10 times").check()
        exports.get_by_label("2025").check()
        retry.get_by_role("button", name="Send the change").click()
        dialog.get_by_role("button", name="Send", exact=True).click()
        expect(dialog).to_be_hidden()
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
