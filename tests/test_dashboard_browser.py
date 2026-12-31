"""Opt-in real Chromium UI test (CI installs Playwright separately)."""
import os

import pytest

from jarvis_hub import preferences
from test_dashboard import fake_ollama, hub, request  # noqa: F401
from test_nebius import fake_nebius  # noqa: F401


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_dashboard_browser_flow(hub, fake_ollama, tmp_path):
    from playwright.sync_api import expect, sync_playwright

    # hub's isolated config fixture was installed first; fake_ollama supplies
    # the model protocol fixture. The browser uses the real loopback API.
    preferences.add_project(str(tmp_path), "demo")
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        # This fixture renders only its local dashboard, never an external page.
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{hub.origin}/assistant#token={hub.token}")
        expect(page.locator("#connection")).to_have_text("Connected · local")
        expect(page.locator("#project-name")).to_have_text("No active project")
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
        expect(page.locator(".user-message").first).to_have_text("Fix the tests <script>alert(1)</script>")
        assert page.locator(".transcript script").count() == 0
        page.locator("#mode").select_option("chat")
        page.locator("#prompt").fill("Say hello")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("hello world", exact=True)).to_be_visible()
        expect(page.get_by_text("Local model · fixture", exact=True)).to_be_visible()
        assert fake_ollama[0][-1]["messages"][-1]["content"] == "Say hello"
        page.locator("#specialist").select_option("code-reviewer")
        page.locator("#prompt").fill("Review the fixture code")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Local model · fixture · code-reviewer", exact=True)).to_be_visible()
        expect(page.locator(".reply").last).to_contain_text("hello world")
        assert "Selected specialist: Code Reviewer" in fake_ollama[0][-1]["messages"][-1]["content"]
        page.get_by_role("button", name="Memory", exact=True).click()
        page.get_by_role("textbox", name="Memory content").fill("Database uses SQLite.")
        page.get_by_role("combobox", name="Memory scope").select_option("demo")
        page.get_by_role("button", name="Save memory", exact=True).click()
        expect(page.get_by_text("Database uses SQLite.", exact=True)).to_be_visible()
        page.get_by_role("button", name="Edit memory", exact=True).click()
        page.get_by_role("textbox", name="Correct memory").fill("Database uses PostgreSQL.")
        page.get_by_role("button", name="Save correction", exact=True).click()
        expect(page.get_by_text("Database uses PostgreSQL.", exact=True)).to_be_visible()
        page.get_by_role("button", name="Conversation", exact=True).click()
        page.locator("#specialist").select_option("")
        page.locator("#prompt").fill("What database?")
        page.get_by_role("checkbox", name="Use saved memory for this reply").check()
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Local model · fixture · 1 memory recalled", exact=True)).to_be_visible()
        assert "PostgreSQL" in fake_ollama[0][-1]["messages"][-1]["content"]
        expect(page.locator("#use-memory")).not_to_be_checked()
        page.get_by_role("button", name="Memory", exact=True).click()
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Delete memory", exact=True).click()
        expect(page.get_by_text("No memories on this page.", exact=True)).to_be_visible()
        # A companion can create a new session and the same dashboard sees it.
        _, companion, _ = request(hub, "/v1/sessions", "POST", {})
        request(hub, "/v1/sessions/" + companion["id"] + "/turns", "POST",
                {"text": "Research current AI", "mode": "plan"})
        expect(page.get_by_role("button", name="Research current AI", exact=True)).to_be_visible(timeout=7000)
        page.get_by_role("button", name="Research current AI", exact=True).click()
        expect(page.get_by_text("Research current AI", exact=True).last).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Tasks & workflows").click()
        expect(page.get_by_text("No tasks recorded.", exact=True)).to_be_visible()
        assert not errors, errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_execution_and_computer_controls_browser(hub, tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_local_api import fake_provider
    from jarvis_hub import ecosystem
    marker = tmp_path / "started"
    fake_provider(tmp_path, monkeypatch, marker=marker)
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid:(pid == "openjarvis",False))
    preferences.add_project(str(tmp_path), "demo")
    preferences.use_project("demo")
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking","--disable-component-update","--disable-sync"])
        page = browser.new_page(viewport={"width":1440,"height":900})
        page.route("**/*",lambda route:route.continue_() if route.request.url.startswith(hub.origin+"/") else route.abort())
        errors=[]; page.on("pageerror",lambda error:errors.append(str(error)))
        page.goto(hub.origin+"/assistant#token="+hub.token)
        expect(page.locator("#connection")).to_have_text("Connected · local")
        page.locator("#mode").select_option("task")
        page.locator("#prompt").fill("Fix fixture tests")
        page.get_by_role("button",name="Request approval",exact=True).click()
        expect(page.get_by_text("openjarvis · pending",exact=True)).to_be_visible()
        expect(page.get_by_text("Exact launch scope")).to_be_visible()
        assert not marker.exists()
        page.get_by_role("button",name="Approve exact scope",exact=True).click()
        expect(page.get_by_role("button",name="Run approved task")).to_be_visible()
        assert not marker.exists()
        page.get_by_role("button",name="Run approved task").click()
        expect(page.get_by_text("synthetic-provider-response",exact=True)).to_be_visible(timeout=12000)
        assert marker.read_text().splitlines() == ["started"]
        page.locator("#mode").select_option("computer")
        page.locator("#prompt").fill("list managed processes")
        page.get_by_role("button",name="Request approval",exact=True).click()
        expect(page.get_by_text("terminal.list · pending",exact=True)).to_be_visible()
        page.get_by_role("button",name="Approve operation",exact=True).click()
        page.get_by_role("button",name="Execute operation",exact=True).click()
        expect(page.get_by_text("terminal.list · succeeded",exact=True)).to_be_visible(timeout=12000)
        page.get_by_role("button",name="Computer controls",exact=True).click()
        expect(page.get_by_role("combobox",name="Computer operation")).to_be_visible()
        page.get_by_role("combobox",name="Computer operation").select_option("filesystem.create")
        path = tmp_path / "ui-created.txt"
        page.get_by_role("textbox",name="Tool argument path").fill(str(path))
        page.get_by_role("textbox",name="Tool argument content").fill("Created after approval.")
        page.get_by_role("button",name="Request operation approval",exact=True).click()
        expect(page.get_by_text("filesystem.create · pending",exact=True)).to_be_visible()
        assert not path.exists()
        page.get_by_role("button",name="Approve operation",exact=True).click()
        assert not path.exists()
        page.get_by_role("button",name="Execute operation",exact=True).click()
        expect(page.get_by_text("filesystem.create · succeeded",exact=True)).to_be_visible(timeout=12000)
        assert path.read_text() == "Created after approval."
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="Emergency stop",exact=True).click()
        expect(page.locator("#computer-stop-state")).to_contain_text("Emergency stop is active")
        expect(page.get_by_role("button",name="Request operation approval")).to_be_disabled()
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="Reset emergency stop",exact=True).click()
        expect(page.get_by_role("button",name="Request operation approval")).to_be_enabled()
        # The browser prepares a distinct background approval; the API's
        # real-daemon test separately exercises the supervisor socket.
        import uuid
        from jarvis_hub import supervisor
        monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
        monkeypatch.setattr(supervisor, "status", lambda: {"running": True, "accepting": True})
        queued = []
        def queue_submission(data):
            queued.append(data)
            return {"id": str(uuid.uuid4()), "state": "queued", "platform": "openjarvis",
                    "payload_persisted": data["durable"]}
        monkeypatch.setattr(supervisor, "rpc", queue_submission)
        page.get_by_role("button", name="Tasks & workflows", exact=True).click()
        expect(page.get_by_text("Supervisor accepting work")).to_be_visible()
        page.get_by_role("textbox", name="Background task", exact=True).fill("Check queued fixture")
        page.get_by_role("spinbutton", name="Queue priority").fill("5")
        page.get_by_role("checkbox", name="Persist approved task for queue recovery").check()
        page.get_by_role("button", name="Request background approval").click()
        expect(page.get_by_text("Background queue priority: 5")).to_be_visible()
        assert not queued
        page.get_by_role("button", name="Approve exact scope", exact=True).click()
        assert not queued
        page.get_by_role("button", name="Queue approved task").click()
        expect(page.get_by_text("Task submitted · queued")).to_be_visible()
        assert len(queued) == 1 and queued[0]["priority"] == 5 and queued[0]["durable"]
        page.get_by_role("button", name="Computer controls", exact=True).click()
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_nebius_one_turn_consent_and_local_return(hub, fake_ollama, fake_nebius):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(hub.origin + "/assistant#token=" + hub.token)
        expect(page.locator("#connection")).to_have_text("Connected · local")
        expect(page.locator("#mode")).to_have_value("chat")
        page.get_by_role("button", name="Models", exact=True).click()
        expect(page.get_by_text("Optional cloud reasoning · fixture/model")).to_be_visible()
        expect(page.get_by_text("5 remaining attempts", exact=False)).to_be_visible()
        page.get_by_role("button", name="Conversation", exact=True).click()
        page.locator("#prompt").fill("Local-only detail")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Local model · fixture", exact=True)).to_be_visible()
        page.locator("#mode").select_option("nebius")
        expect(page.locator("#use-memory")).to_be_disabled()
        page.locator("#prompt").fill("Design an API")
        page.get_by_role("button", name="Send to Nebius", exact=True).click()
        assert not fake_nebius[0]
        page.locator("#allow-cloud").check()
        page.get_by_role("button", name="Send to Nebius", exact=True).click()
        expect(page.get_by_text("Nebius · fixture/model", exact=True)).to_be_visible()
        expect(page.get_by_text("Reported usage: 110 input · 20 output tokens")).to_be_visible()
        expect(page.locator("#mode")).to_have_value("chat")
        expect(page.locator("#allow-cloud")).not_to_be_checked()
        assert len(fake_nebius[0]) == 1
        assert "Local-only detail" not in str(fake_nebius[0])
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#mode").select_option("nebius")
        expect(page.locator("#cloud-consent-label")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Models", exact=True).click()
        expect(page.get_by_text("4 remaining attempts", exact=False)).to_be_visible()
        from test_nebius import plan_step, reply, suggested
        fake_nebius[1]["body"] = reply(suggested(plan_step("compare"), plan_step("review", depends_on=["compare"])))
        page.get_by_role("button", name="Conversation", exact=True).click()
        page.locator("#mode").select_option("nebius_plan")
        expect(page.locator("#specialist")).to_be_disabled()
        page.locator("#prompt").fill("Compare databases")
        page.locator("#allow-cloud").check()
        page.get_by_role("button", name="Send to Nebius", exact=True).click()
        expect(page.get_by_text("Validated dependency graph · review only")).to_be_visible()
        expect(page.get_by_text("review · openjarvis", exact=True)).to_be_visible()
        expect(page.locator("#mode")).to_have_value("chat")
        assert len(fake_nebius[0]) == 2
        assert not errors, errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_temporary_conversation_discard_and_cloud_mode_reset(hub, fake_ollama):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(hub.origin + "/assistant#token=" + hub.token)
        expect(page.locator("#connection")).to_have_text("Connected · local")
        page.locator("#mode").select_option("nebius")
        page.locator("#allow-cloud").check()
        page.locator("#mode").select_option("nebius_plan")
        expect(page.locator("#allow-cloud")).not_to_be_checked()
        page.locator("#mode").select_option("chat")
        page.locator("#temporary-conversation").check()
        expect(page.locator("#use-memory")).to_be_disabled()
        page.locator("#prompt").fill("Private session fixture")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Local model · fixture", exact=True)).to_be_visible()
        discard = page.get_by_role("button", name="Discard temporary conversation")
        expect(discard).to_be_enabled()
        discard.click()
        expect(page.get_by_text("Private session fixture", exact=True)).to_have_count(0)
        expect(page.locator("#temporary-conversation")).not_to_be_checked()
        assert not hub.sessions.list()
        assert not hub.sessions._sessions
        browser.close()


SPEECH_DOUBLE = """
window.__spoken = [];  // stand-in for the browser's speech engine; the page's own speaker is real
speechSynthesis.speak = u => { window.__spoken.push(u.text); setTimeout(() => u.onend && u.onend(), 30); };
"""


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_assistant_page_speaks_replies_in_order_and_shares_the_mute(hub, fake_ollama, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import voice_tts
    monkeypatch.setattr(voice_tts, "_roots", lambda: [])  # no local voice: the page uses the browser voice
    fake_ollama[1][:] = [
        {"message": {"content": "First **point** is ready. "}, "done": False},
        {"message": {"content": "Here is code:\n```python\nprint('hidden_code')\n```\nSecond point follows. "}, "done": False},
        {"message": {"content": "See [the guide](https://example.test/x).\n\n| a | b |\n| 1 | 2 |\n\nLast one"}, "done": True}]
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script(SPEECH_DOUBLE)
        page.goto(hub.origin + "/assistant#token=" + hub.token)
        expect(page.locator("#connection")).to_have_text("Connected · local")
        # A fresh installation speaks without any setup, and nothing is said before the user asks.
        expect(page.get_by_role("button", name="Voice on")).to_have_attribute("aria-pressed", "true")
        assert voice_tts.status()["saved"] is False and page.evaluate("window.__spoken") == []
        page.locator("#prompt").fill("Give me three points")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Last one")).to_be_visible()
        page.wait_for_timeout(1500)
        said = " ".join(page.evaluate("window.__spoken"))
        # Whole sentences in the order written; no Markdown marks, code, table rows or raw links.
        assert said == "First point is ready. Here is code: Second point follows. See the guide. Last one"
        # Mute here is the shared mute: stored on the server, obeyed by every client.
        page.get_by_role("button", name="Voice on").click()
        expect(page.get_by_role("button", name="Voice off")).to_be_visible()
        assert voice_tts.settings()["enabled"] is False
        page.locator("#prompt").fill("Again")
        page.get_by_role("button", name="Send", exact=True).click()
        expect(page.get_by_text("Last one")).to_have_count(2)
        page.wait_for_timeout(800)
        assert " ".join(page.evaluate("window.__spoken")) == said  # nothing more was spoken
        # Unmuted from elsewhere (as DO.IT or the Command Centre would): this page follows.
        voice_tts.update_settings({"enabled": True})
        expect(page.get_by_role("button", name="Voice on")).to_be_visible(timeout=8000)
        assert not errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_a_notice_survives_the_background_sync(hub):
    """The idle sync (every 3.5 s) used to clear whatever notice was showing, so "Task submitted · queued"
    vanished whenever the sync fired just after it appeared."""
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.clock.install()  # the test, not the wall clock, decides when the sync timer fires
        page.goto(f"{hub.origin}/assistant#token={hub.token}")
        expect(page.locator("#connection")).to_have_text("Connected · local")
        page.evaluate("notice('Task submitted · queued')")
        with page.expect_response(hub.origin + "/v1/sessions"):  # the sync's own request: it really ran
            page.clock.run_for(3600)
        expect(page.locator("#notice")).to_have_text("Task submitted · queued")
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_settings_shows_seven_live_categories_and_real_controls(hub, fake_ollama):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(hub.origin + "/assistant#token=" + hub.token)
        expect(page.locator("#connection")).to_have_text("Connected · local")
        page.get_by_role("button", name="Settings", exact=True).click()
        tabs = page.locator(".settings-tabs button")
        expect(tabs).to_have_count(7)
        assert tabs.all_inner_texts() == ["General", "AI Models", "Voice", "Screen", "Memory", "Privacy", "System"]
        expect(page.locator("#settings-panel")).to_contain_text("General")
        for name in ["General", "AI Models", "Voice", "Screen", "Memory", "Privacy", "System"]:
            page.get_by_role("tab", name=name, exact=True).click()
            expect(page.get_by_role("tab", name=name, exact=True)).to_have_attribute("aria-selected", "true")
            expect(page.locator("#settings-panel .settings-card")).to_be_visible()
        page.get_by_role("tab", name="AI Models", exact=True).click()
        expect(page.locator("#settings-panel")).to_contain_text("Selected model: fixture")
        page.get_by_role("tab", name="Memory", exact=True).click()
        expect(page.locator("#settings-panel")).to_contain_text("Working layer:")
        expect(page.locator("#settings-panel")).to_contain_text("Semantic layer:")
        page.get_by_role("tab", name="Screen", exact=True).click()
        expect(page.locator("#settings-panel")).to_contain_text("Local OCR:")
        page.get_by_role("tab", name="Voice", exact=True).click()
        toggle = page.get_by_role("checkbox", name="Voice replies enabled")
        expect(toggle).to_be_checked()
        with page.expect_response(hub.origin + "/v1/voice/settings"):
            toggle.uncheck()
        expect(page.get_by_role("checkbox", name="Voice replies enabled")).not_to_be_checked(timeout=5000)
        from jarvis_hub import voice_tts
        assert voice_tts.settings()["enabled"] is False
        page.get_by_role("tab", name="Privacy", exact=True).click()
        expect(page.locator("#settings-panel")).to_contain_text("deterministic local rules")
        page.get_by_role("tab", name="System", exact=True).click()
        expect(page.locator("#settings-panel")).to_contain_text("Local runtime: JARVIS")
        expect(page.locator("#settings-panel")).to_contain_text("EMO desktop owns it")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
