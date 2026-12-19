"""Opt-in real Chromium UI test (CI installs Playwright separately)."""
import os

import pytest

from jarvis_hub import preferences
from test_dashboard import fake_ollama, hub, request  # noqa: F401


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_dashboard_browser_flow(hub, fake_ollama, tmp_path):
    from playwright.sync_api import expect, sync_playwright

    # hub's isolated config fixture was installed first; fake_ollama supplies
    # the model protocol fixture. The browser uses the real loopback API.
    preferences.add_project(str(tmp_path), "demo")
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{hub.origin}/#token={hub.token}")
        expect(page.locator("#connection")).to_have_text("Connected · local")
        expect(page.locator("#project-name")).to_have_text("No active project")
        expect(page.locator("#workspace-status")).to_be_hidden()
        expect(page.locator("#navigation")).to_be_visible()
        assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(17, 17, 17)"
        page.get_by_role("button", name="Workspace status").click()
        expect(page.locator("#workspace-status")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#workspace-status")).to_be_hidden()
        page.get_by_role("button", name="Menu", exact=True).click()
        expect(page.locator("#navigation")).to_be_hidden()
        page.get_by_role("button", name="Menu", exact=True).click()
        expect(page.locator("#navigation")).to_be_visible()
        assert hub.token not in page.url
        page.get_by_role("button", name="Projects", exact=True).click()
        expect(page.get_by_text("demo", exact=True)).to_be_visible()
        page.get_by_role("button", name="Select project").click()
        expect(page.locator("#project-name")).to_have_text("demo")
        page.get_by_role("button", name="Models", exact=True).click()
        expect(page.get_by_text("fixture", exact=True)).to_be_visible()
        page.get_by_role("button", name="Select", exact=True).click()
        expect(page.locator("#model-name")).to_have_text("fixture")
        page.get_by_role("button", name="Conversation", exact=True).click()
        page.locator("#mode").select_option("plan")
        page.locator("#prompt").fill("Fix the tests <script>alert(1)</script>")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Plan preview · not executed")).to_be_visible()
        expect(page.locator(".plan-step").first).to_be_visible()
        expect(page.locator(".user-message > div").first).to_have_text("Fix the tests <script>alert(1)</script>")
        assert page.locator(".transcript script").count() == 0
        page.locator("#mode").select_option("chat")
        page.locator("#prompt").fill("Say hello")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("hello world", exact=True)).to_be_visible()
        expect(page.get_by_text("Local model · fixture", exact=True)).to_be_visible()
        assert fake_ollama[0][-1]["messages"][-1]["content"] == "Say hello"
        fake_ollama[1][:] = [{"message": {"content": "**Bold**\n\n- List item\n\n| Item | Value |\n| --- | --- |\n| A | 7 |\n\n```python\nprint(1)\n```"}, "done": True}]
        page.locator("#prompt").fill("Show formatting")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.locator(".reply strong", has_text="Bold")).to_be_visible()
        expect(page.locator(".reply li", has_text="List item")).to_be_visible()
        expect(page.locator(".reply table td", has_text="7")).to_be_visible()
        expect(page.locator(".code-block code")).to_have_text("print(1)")
        page.get_by_role("button", name="Light theme").click()
        assert page.locator("html").get_attribute("data-theme") == "light"
        page.get_by_role("button", name="Memory library").click()
        page.get_by_role("textbox", name="Memory content").fill("Prefer Python <img src=x onerror=alert(1)>")
        page.get_by_role("combobox", name="Memory category").select_option("preference")
        page.get_by_role("button", name="Save memory", exact=True).click()
        expect(page.get_by_text("Prefer Python <img src=x onerror=alert(1)>", exact=True)).to_be_visible()
        assert page.locator(".memory-card img").count() == 0
        page.get_by_role("searchbox", name="Search memory").fill("Python")
        page.get_by_role("button", name="Search", exact=True).click()
        expect(page.locator(".memory-card")).to_have_count(1)
        page.once("dialog", lambda dialog: dialog.accept("Prefer clear Python examples"))
        page.get_by_role("button", name="Correct", exact=True).click()
        expect(page.get_by_text("Prefer clear Python examples", exact=True)).to_be_visible()
        page.get_by_text("Include archived").click()
        expect(page.locator(".memory-card")).to_have_count(2)
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Delete", exact=True).first.click()
        expect(page.locator(".memory-card")).to_have_count(1)
        # A companion can create a new session and the same dashboard sees it.
        _, companion, _ = request(hub, "/v1/sessions", "POST", {})
        request(hub, "/v1/sessions/" + companion["id"] + "/turns", "POST",
                {"text": "Research current AI", "mode": "plan"})
        expect(page.get_by_role("button", name="Research current AI", exact=True)).to_be_visible(timeout=7000)
        page.get_by_role("button", name="Research current AI", exact=True).click()
        expect(page.get_by_text("Research current AI", exact=True).last).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#navigation")).to_be_hidden()
        page.get_by_role("button", name="Menu", exact=True).click()
        expect(page.locator("#navigation")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Tasks & workflows").click()
        expect(page.get_by_text("No tasks recorded.", exact=True)).to_be_visible()
        expect(page.locator("#navigation")).to_be_hidden()
        page.get_by_role("button", name="Workspace status").click()
        expect(page.locator("#workspace-status")).to_be_visible()
        page.get_by_role("button", name="Menu", exact=True).click()
        expect(page.locator("#workspace-status")).to_be_hidden()
        expect(page.locator("#navigation")).to_be_visible()
        assert not errors, errors
        browser.close()
