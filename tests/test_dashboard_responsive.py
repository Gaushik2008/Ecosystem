"""Opt-in real Chromium responsive review for the dashboard (P3)."""
import json
import os
from pathlib import Path

import pytest

from jarvis_hub import preferences
from test_dashboard import fake_ollama, hub, request  # noqa: F401

VIEWPORTS = [(1920, 1080), (1440, 900), (1366, 768), (768, 1024), (390, 844)]
VIEWS = {
    "conversation": "Conversation",
    "tasks": "Tasks & workflows",
    "computer": "Computer controls",
    "agents": "Agents",
    "projects": "Projects",
    "memory": "Memory",
    "models": "Models",
}
SCREENSHOT_DIR = os.environ.get("P3_SCREENSHOT_DIR")
REVIEW_JSON = os.environ.get("P3_REVIEW_JSON")


def _browser(browser_api):
    return browser_api.chromium.launch(
        executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
        args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])


def _connect(page, hub):
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
               else route.abort())
    page.goto(f"{hub.origin}/assistant#token={hub.token}")
    page.locator("#connection").wait_for()
    page.wait_for_function("document.getElementById('connection').textContent === 'Connected · local'")


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_dashboard_responsive_views(hub, fake_ollama, tmp_path):  # noqa: F811
    from playwright.sync_api import expect, sync_playwright

    preferences.add_project(str(tmp_path), "demo")
    preferences.use_project("demo")
    code, _, _ = request(hub, "/v1/memory", "POST",
                         {"content": "Dashboard uses a charcoal theme.", "category": "fact",
                          "scope": "global", "project": None})
    assert code == 201
    _, session, _ = request(hub, "/v1/sessions", "POST", {})
    request(hub, "/v1/sessions/" + session["id"] + "/turns", "POST",
            {"text": "Review the dashboard layout", "mode": "plan"})
    screenshots = []
    if SCREENSHOT_DIR:
        Path(SCREENSHOT_DIR).mkdir(parents=True, exist_ok=True)
    with sync_playwright() as browser_api:
        browser = _browser(browser_api)
        page = browser.new_page(viewport={"width": VIEWPORTS[0][0], "height": VIEWPORTS[0][1]})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        _connect(page, hub)
        report = {"browser": browser.version, "viewports": [], "screenshots": screenshots}
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            rows = []
            for view, title in VIEWS.items():
                page.locator(f'nav button[data-view="{view}"]').click()
                expect(page.locator("#view-title")).to_have_text(title)
                expect(page.locator("#conversation" if view == "conversation" else "#workspace")).to_be_visible()
                if view != "conversation":
                    page.wait_for_function(
                        "document.querySelector('#workspace h2, #workspace p') !== null")
                overflow = page.evaluate(
                    "document.documentElement.scrollWidth - window.innerWidth")
                assert overflow <= 1, f"{view} overflows {width}x{height} by {overflow}px"
                controls = page.evaluate("""() => {
                  const hidden = node => node.closest('[hidden]') || getComputedStyle(node).display === 'none';
                  return [...document.querySelectorAll('button,input,select,textarea,summary')]
                    .filter(node => !hidden(node) && node.getClientRects().length > 0)
                    .map(node => {
                      const rect = node.getBoundingClientRect();
                      return {tag: node.tagName, name: (node.innerText || node.getAttribute('aria-label') ||
                        node.getAttribute('placeholder') || '').trim().slice(0, 60),
                        width: rect.width, height: rect.height};
                    });
                }""")
                for control in controls:
                    assert control["width"] > 0 and control["height"] > 0, (view, control)
                    if control["tag"] == "BUTTON":
                        assert control["name"], (view, control)
                rows.append({"view": view, "overflow_px": overflow, "visible_controls": len(controls)})
                if SCREENSHOT_DIR:
                    page.wait_for_timeout(220)
                    path = Path(SCREENSHOT_DIR) / f"{width}x{height}-{view}.png"
                    page.screenshot(path=str(path))
                    screenshots.append(str(path))
            report["viewports"].append({"width": width, "height": height, "views": rows})
        assert not errors, errors
        if REVIEW_JSON:
            Path(REVIEW_JSON).parent.mkdir(parents=True, exist_ok=True)
            Path(REVIEW_JSON).write_text(json.dumps(report, indent=2) + "\n")
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_dashboard_mobile_controls_work(hub, fake_ollama, tmp_path):  # noqa: F811
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as browser_api:
        browser = _browser(browser_api)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        _connect(page, hub)
        # Sidebar controls: new conversation, search, refresh and disconnect/reconnect.
        page.get_by_role("button", name="+ New conversation", exact=True).click()
        expect(page.locator(".welcome")).to_be_visible()
        page.locator("#search").fill("no-match")
        expect(page.locator("#sessions .session-row")).to_have_count(0)
        page.locator("#search").fill("")
        page.locator("#refresh").click()
        expect(page.locator("#connection")).to_have_text("Connected · local")
        page.locator("#disconnect").click()
        expect(page.locator("#auth")).to_be_visible()
        expect(page.locator("#connection")).to_have_text("Disconnected")
        page.locator("#token").fill(hub.token)
        page.get_by_role("button", name="Connect", exact=True).click()
        expect(page.locator("#connection")).to_have_text("Connected · local")
        # Composer controls at phone width and a temporary plan turn.
        page.locator("#prompt").fill("Plan a phone layout check")
        page.locator("#mode").select_option("plan")
        page.locator("#temporary-conversation").check()
        expect(page.get_by_text("Temporary conversation (not listed, no automatic memory)", exact=True)).to_be_visible()
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Plan preview · not executed")).to_be_visible()
        expect(page.locator(".temporary-notice")).to_be_visible()
        # Memory controls at phone width: add, correct, delete.
        page.locator('nav button[data-view="memory"]').click()
        page.get_by_role("textbox", name="Memory content").fill("Phone memory about tea.")
        page.get_by_role("combobox", name="Memory scope").select_option("")
        page.get_by_role("button", name="Save memory", exact=True).click()
        expect(page.get_by_text("Phone memory about tea.", exact=True)).to_be_visible()
        page.get_by_role("button", name="Edit memory", exact=True).click()
        page.get_by_role("textbox", name="Correct memory").fill("Phone memory about coffee.")
        page.get_by_role("button", name="Save correction", exact=True).click()
        expect(page.get_by_text("Phone memory about coffee.", exact=True)).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Delete memory", exact=True).click()
        expect(page.get_by_text("No memories on this page.", exact=True)).to_be_visible()
        # Automatic extraction toggle is visible and works.
        page.locator("#memory-extraction").check()
        expect(page.get_by_text("Automatic extraction is on.", exact=True)).to_be_visible()
        page.locator("#memory-extraction").uncheck()
        expect(page.get_by_text("Automatic extraction is off.", exact=True)).to_be_visible()
        # Project registration and selection controls at phone width.
        page.locator('nav button[data-view="projects"]').click()
        page.get_by_role("textbox", name="Project directory path").fill(str(tmp_path))
        page.get_by_role("textbox", name="Optional project name").fill("demo")
        page.get_by_role("button", name="Register project", exact=True).click()
        expect(page.get_by_text("demo", exact=True).first).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_dashboard_remaining_controls_work(hub, fake_ollama, tmp_path):  # noqa: F811
    from playwright.sync_api import expect, sync_playwright

    preferences.add_project(str(tmp_path), "demo")
    for index in range(5):
        code, _, _ = request(hub, "/v1/memory", "POST",
                             {"content": f"Paged memory {index}.", "category": "fact",
                              "scope": "global", "project": None})
        assert code == 201
    code, approval, _ = request(hub, "/v1/approvals", "POST",
                                {"platform": "openjarvis", "task": "Deny fixture task"})
    assert code == 201
    with sync_playwright() as browser_api:
        browser = _browser(browser_api)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        _connect(page, hub)
        # Memory pager next/previous.
        page.locator('nav button[data-view="memory"]').click()
        expect(page.get_by_text("Page 1", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Previous page", exact=True)).to_be_disabled()
        page.get_by_role("button", name="Next page", exact=True).click()
        expect(page.get_by_text("Page 2", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Previous page", exact=True)).to_be_enabled()
        page.get_by_role("button", name="Previous page", exact=True).click()
        expect(page.get_by_text("Page 1", exact=True)).to_be_visible()
        # Message approval deny.
        page.locator('nav button[data-view="tasks"]').click()
        expect(page.get_by_text("Deny fixture task", exact=True)).to_be_visible()
        page.get_by_role("button", name="Deny", exact=True).click()
        for _ in range(50):
            _, approvals, _ = request(hub, "/v1/approvals")
            state = next(row["state"] for row in approvals["approvals"] if row["id"] == approval["id"])
            if state == "denied":
                break
            page.wait_for_timeout(100)
        assert state == "denied"
        # Provider automatic routing.
        page.locator('nav button[data-view="agents"]').click()
        page.get_by_role("button", name="Use automatic routing", exact=True).click()
        page.wait_for_timeout(300)
        assert not page.locator("#notice").is_visible() or not page.locator("#notice").inner_text()
        # Model reset and selection.
        page.locator('nav button[data-view="models"]').click()
        expect(page.get_by_text("fixture", exact=False).first).to_be_visible()
        page.get_by_role("button", name="Reset to OpenJarvis default", exact=True).click()
        page.wait_for_timeout(300)
        assert not page.locator("#notice").is_visible() or not page.locator("#notice").inner_text()
        # Audit trail verification.
        page.locator('nav button[data-view="computer"]').click()
        page.get_by_role("button", name="Verify audit trail", exact=True).click()
        expect(page.locator("#notice")).to_be_visible()
        expect(page.locator("#notice")).to_contain_text("Audit chain verified")
        # Create and delete a conversation from the sidebar.
        page.get_by_role("button", name="+ New conversation", exact=True).click()
        expect(page.locator(".welcome")).to_be_visible()
        rows = page.locator("#sessions .session-row")
        expect(rows.first).to_be_visible()
        before = rows.count()
        page.once("dialog", lambda dialog: dialog.accept())
        rows.first.locator("button[aria-label^='Delete conversation']").click()
        for _ in range(50):
            if rows.count() == before - 1:
                break
            page.wait_for_timeout(100)
        assert rows.count() == before - 1
        assert not errors, errors
        browser.close()
