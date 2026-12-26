"""Opt-in real Chromium checks for the JARVIS Command Centre (/hq) against the real loopback API."""
import os
import re
import uuid

import pytest

from jarvis_hub import db, hq_store
from test_dashboard import fake_ollama, hub  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                                reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")

LEGACY = [{"id": "legacy1", "k": "project", "t": "BriefReady", "d": "", "st": 1},
          {"id": "legacy2", "k": "hack", "t": "Titan Watch Face", "d": "2099-01-10", "st": 0}]


def _browser(api):
    return api.chromium.launch(executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
                               args=["--disable-background-networking", "--disable-component-update"])


def _open(browser, hub, size=(1440, 900), legacy=False):
    import json
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
               else route.abort())
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    if legacy:
        page.add_init_script(f"if(!localStorage.getItem('jarvis-hq-imported'))"
                             f"localStorage.setItem('halcyon-hq-v1', {json.dumps(json.dumps(LEGACY))})")
    page.goto(f"{hub.origin}/hq#token={hub.token}")
    _ready(page)
    return page


def _ready(page):
    from playwright.sync_api import expect
    expect(page.locator("body")).to_have_attribute("data-link", "ok", timeout=15000)
    expect(page.locator("#boot")).to_have_count(0, timeout=15000)  # people cannot interact under the boot overlay


def _eventually(page, check, timeout=8):
    """Poll with page.wait_for_timeout, not time.sleep: sync Playwright runs route
    handlers only inside Playwright calls, so sleeping would stall routed requests."""
    import time
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition not reached"
        page.wait_for_timeout(50)


def _say(page, text):
    page.locator("#in").fill(text)
    page.locator("#in").press("Enter")


def _add(page, text):
    """Add an entry by command: the Command Centre asks for what is missing, then asks before saving."""
    from playwright.sync_api import expect
    _say(page, text)
    chat = page.locator("#chat")
    expect(chat).to_be_visible()
    for _ in range(6):
        for name in ("Save", "No time", "No date"):
            button = chat.get_by_role("button", name=name, exact=True)
            if button.count():
                button.click()
                break
        if chat.is_hidden():
            return
    raise AssertionError("the entry was not saved: " + chat.inner_text())


def _edit(page, title):
    """Open an entry's editor from the board."""
    page.locator("#board .it .open", has_text=title).first.click()
    return page.locator("dialog[aria-label='Edit entry']")


def test_command_centre_persists_syncs_and_reacts(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub, legacy=True)
        assert hub.token not in page.url
        # Browser data migrates once, without duplicates on reload.
        expect(page.locator("#log")).to_contain_text("migrated 2 browser entries")
        _say(page, "task revise DSA today")
        expect(page.locator("#chat")).to_contain_text("What time?")  # nothing is saved before the user confirms
        assert len(hq_store.get_state()["items"]) == 2
        page.keyboard.press("Escape")
        expect(page.locator("#chat")).to_be_hidden()
        assert len(hq_store.get_state()["items"]) == 2
        _add(page, "task revise DSA today")
        expect(page.locator("#log")).to_contain_text("added · revise DSA")
        _eventually(page, lambda: [i["t"] for i in hq_store.get_state()["items"]]
                    == ["BriefReady", "Titan Watch Face", "revise DSA"])
        expect(page.locator("#log")).to_contain_text("added · revise DSA")
        expect(page.locator("#due")).to_contain_text("Titan Watch Face")

        other = _open(browser, hub)
        page.reload()
        _ready(page)
        assert [i["t"] for i in hq_store.get_state()["items"]].count("BriefReady") == 1

        # A change in one window reaches the other through the event stream.
        _add(page, "project Orbit 27")
        expect(other.locator("#log")).to_contain_text("added · Orbit 27", timeout=8000)
        other.get_by_role("button", name="Projects").click()
        expect(other.locator("#board")).to_contain_text("Orbit 27")

        # The focus timer is server-held: it survives a refresh and appears in other windows.
        _say(page, "timer 25")
        expect(page.locator("#timer")).to_contain_text("T- 2")
        expect(page.locator("#mode")).to_have_text("Focus")
        page.reload()
        expect(page.locator("#timer")).to_contain_text("T- 2", timeout=15000)
        expect(other.locator("#timer")).to_contain_text("T- 2", timeout=8000)
        _say(page, "pause")
        expect(page.locator("#timer")).to_contain_text("PAUSED")
        _say(page, "reset")
        expect(page.locator("#timer")).to_have_text("")
        assert hq_store.timer_state()["history"][0]["completed"] == 0

        # The core reflects real task state from the runtime event stream.
        task = str(uuid.uuid4())
        with db.connect() as conn:
            db.record_event(conn, "task", task, "state", state="running")
        expect(page.locator("#mode")).to_have_text("Executing", timeout=8000)
        with db.connect() as conn:
            db.record_event(conn, "task", task, "state", state="failed")
        expect(page.locator("#mode")).to_have_text("Error", timeout=8000)

        # Slash commands reach the Ecosystem command engine; mutations are refused.
        _say(page, "/help")
        expect(page.locator("#ans")).to_be_visible()
        _say(page, "/settings set x y")
        expect(page.locator("#say")).to_contain_text("read-only", timeout=8000)

        # Home has only the reference panels; measured host values are in the System tab.
        expect(page.locator("#sysvitals")).to_have_count(0)
        expect(page.locator("header a")).to_have_count(0)
        page.locator("#nav button", has_text="System").click()
        expect(page.locator("#sysvitals")).to_contain_text("Agents:", timeout=8000)
        assert not page.errors and not other.errors
        browser.close()


def test_landing_page_is_the_command_centre_and_old_chat_links_still_open_the_chat(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = browser.new_page()
        page.goto(f"{hub.origin}/#token={hub.token}")
        expect(page).to_have_title("JARVIS Command Centre")
        expect(page.locator("#orb")).to_be_visible()
        expect(page.locator("body")).to_have_attribute("data-link", "ok", timeout=15000)
        link = browser.new_page()  # a chat link from DO.IT opens in its own tab
        link.goto(f"{hub.origin}/#token={hub.token}&session=00000000-0000-4000-8000-000000000000")
        link.wait_for_url(hub.origin + "/assistant**", timeout=8000)
        expect(link).to_have_title("Jarvis | Ecosystem")
        browser.close()


def test_without_token_shows_offline_instead_of_fake_data(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = browser.new_page()
        page.goto(f"{hub.origin}/hq")
        expect(page.locator("#mode")).to_have_text("No session")
        expect(page.locator("#say")).to_contain_text("Not connected", timeout=8000)
        assert page.locator("#board .row").count() == 0
        browser.close()


@pytest.mark.parametrize("size", [(1366, 768), (1440, 900), (1920, 1080), (2560, 1440), (768, 1024), (390, 844)])
def test_no_horizontal_overflow(hub, size):
    from playwright.sync_api import sync_playwright
    hq_store.save_state([{"id": f"i{n}", "k": "planner", "t": "A long task title " * 8, "d": "2099-01-01", "st": 0}
                         for n in range(12)], None, 0)
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub, size)
        for tab in ("Home", "Planner", "Hackathons"):
            page.get_by_role("button", name=tab).first.click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (size, tab)
        assert not page.errors
        browser.close()


def test_internship_details_persist_and_feed_the_radar(hub):
    from playwright.sync_api import expect, sync_playwright
    hq_store.save_state([{"id": "in1", "k": "intern", "t": "Acme", "d": "", "st": 1}], None, 0)
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        page.get_by_role("button", name="Internships").click()
        editor = _edit(page, "Acme")
        editor.get_by_label("Role", exact=True).fill("ML intern")
        editor.get_by_label("Interview", exact=True).fill("2099-03-04")
        editor.get_by_label("Priority").select_option("3")
        editor.get_by_label("Time").fill("18:30")
        editor.get_by_label("Link").fill("https://example.test/apply")
        editor.get_by_label("Notes").fill("Bring the portfolio")
        editor.get_by_placeholder("Add a step and press Enter").fill("Revise graphs")
        editor.get_by_placeholder("Add a step and press Enter").press("Enter")
        editor.get_by_role("button", name="Save").click()
        _eventually(page, lambda: hq_store.get_state()["items"][0].get("x") == {
            "role": "ML intern", "interview": "2099-03-04", "p": "3", "tm": "18:30", "link": "https://example.test/apply",
            "note": "Bring the portfolio", "sub": '[{"t":"Revise graphs","done":false}]'})
        expect(page.locator("#due")).to_contain_text("Acme · interview")
        expect(page.locator("#board .it.high")).to_contain_text("0/1")
        page.reload()
        _ready(page)
        page.get_by_role("button", name="Internships").click()
        editor = _edit(page, "Acme")
        expect(editor.get_by_label("Role")).to_have_value("ML intern")
        expect(editor.get_by_label("Notes")).to_have_value("Bring the portfolio")
        expect(editor.get_by_label("Step", exact=True)).to_have_value("Revise graphs")
        # Board view: moving a card to the next lane changes its status on the server.
        editor.get_by_role("button", name="Cancel").click()
        page.get_by_role("button", name="Board", exact=True).click()
        page.get_by_role("button", name="Move Acme to Test").click()
        _eventually(page, lambda: hq_store.get_state()["items"][0]["st"] == 2)
        # Delete, then undo.
        _edit(page, "Acme").get_by_role("button", name="Delete").click()
        _eventually(page, lambda: hq_store.get_state()["items"] == [])
        expect(page.locator("#undo")).to_have_attribute("aria-label", "Undo delete of Acme")
        page.locator("#undo").click()
        _eventually(page, lambda: [i["t"] for i in hq_store.get_state()["items"]] == ["Acme"])
        assert not page.errors
        browser.close()


def test_natural_language_and_voice_controls(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        sent = []
        page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("/v1/hq/command") else None)
        _say(page, "show my running agents")
        expect(page.locator("#ans h2")).to_have_text("/tasks")
        _say(page, "check repository status")
        expect(page.locator("#ans h2")).to_have_text("/status")
        _say(page, "start a 25 minute focus session")
        expect(page.locator("#timer")).to_contain_text("T- 2")
        _eventually(page, lambda: hq_store.timer_state()["planned_seconds"] == 1500)
        from jarvis_hub import voice_tts
        # Speech is on for a fresh installation; the microphone and wake word stay off until used.
        expect(page.get_by_role("button", name="Voice on")).to_have_attribute("aria-pressed", "true")
        assert voice_tts.status()["saved"] is False and page.evaluate("voice.wake") is False
        _say(page, "mute")
        expect(page.get_by_role("button", name="Voice off")).to_have_attribute("aria-pressed", "false")
        assert voice_tts.settings()["enabled"] is False  # stored on the server, shared with DO.IT
        page.reload()
        _ready(page)
        expect(page.get_by_role("button", name="Voice off")).to_be_visible()  # a saved mute survives a reload
        _say(page, "stop speaking")
        _say(page, "unmute")
        expect(page.get_by_role("button", name="Voice on")).to_be_visible()
        assert voice_tts.settings()["enabled"] is True
        assert len(sent) == 2 and not page.errors
        browser.close()


def test_knowledge_graph_links_real_memories_and_repositories(hub, tmp_path):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import memory, preferences
    preferences.add_project(str(tmp_path), "BriefReady")
    hq_store.save_state([{"id": "p1", "k": "project", "t": "BriefReady", "d": "", "st": 1}], None, 0)
    memory.save_memory("BriefReady ships summaries to the team every Friday.")
    memory.save_memory("Unrelated preference for dark editors.")
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        page.get_by_role("button", name="Graph").click()
        # me + 5 areas + 1 item, then repository, memory hub and two memories
        expect(page.locator("#kg")).to_have_attribute("aria-label", re.compile(r"with 11 nodes"), timeout=8000)
        assert not page.errors
        browser.close()


def test_command_centre_runs_an_approved_agent_task(hub, tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import ecosystem, preferences
    from test_local_api import fake_provider
    fake_provider(tmp_path, monkeypatch, output="fixture agent finished the analysis")
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (pid == "openjarvis", False))
    preferences.add_project(str(tmp_path), "demo")
    preferences.use_project("demo")
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        # Deny path: nothing runs.
        _say(page, "run summarize the README")
        expect(page.locator("#ans h2")).to_have_text("Approve agent task")
        expect(page.locator("#mode")).to_have_text("Awaiting approval")
        page.get_by_role("button", name="Deny").click()
        expect(page.locator("#say")).to_contain_text("Nothing ran", timeout=8000)
        # Approve path: auto-routed to the detected provider, executed for real, result shown.
        _say(page, "analyse this project")
        expect(page.locator("#ans")).to_contain_text("openjarvis")
        expect(page.locator("#ans")).to_contain_text(str(tmp_path.resolve()))
        page.get_by_role("button", name="Approve and run").click()
        expect(page.locator("#ans h2")).to_have_text("Agent task · succeeded", timeout=15000)
        expect(page.locator("#ans")).to_contain_text("fixture agent finished the analysis")
        expect(page.locator("#log")).to_contain_text("succeeded")
        assert not page.errors
        browser.close()


def test_command_centre_reports_when_no_agent_is_available(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        _say(page, "do refactor the parser")
        expect(page.locator("#ans h2")).to_have_text("Agent task not started")
        expect(page.locator("#ans")).to_contain_text("No eligible foreground provider")
        browser.close()


def test_recurring_task_reminders_and_briefing(hub):
    from datetime import date
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import hq_reminders
    today = date.today().isoformat()
    hq_store.save_state([{"id": "gym", "k": "planner", "t": "Gym session", "d": today, "st": 0}], None, 0)
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        page.get_by_role("button", name="Planner").click()
        editor = _edit(page, "Gym session")
        editor.get_by_label("Repeat").select_option("d")
        editor.get_by_role("button", name="Save").click()
        _eventually(page, lambda: hq_store.get_state()["items"][0].get("x") == {"repeat": "daily"})
        page.get_by_role("button", name="Mark Gym session done").click()
        _eventually(page, lambda: len(hq_store.get_state()["items"]) == 2)
        # The next occurrence created by the server appears at once, without a refresh.
        expect(page.locator("#board .it:not(.done)")).to_contain_text("Gym session", timeout=8000)
        expect(page.locator("#board .it:not(.done)")).to_contain_text("Daily")
        _say(page, "quiet hours 3 to 4")
        _say(page, "reminders on")
        expect(page.locator("#say")).to_contain_text("Reminders on", timeout=8000)
        hq_store.save_state(hq_store.get_state()["items"] + [{"id": "r1", "k": "planner", "t": "Pay rent", "d": today, "st": 0}],
                            None, hq_store.get_state()["version"])
        page.wait_for_timeout(300)
        hq_reminders.update_settings({"health": False, "quiet_start": 3, "quiet_end": 3})
        assert any("Pay rent" in t for t in hq_reminders.tick())
        expect(page.locator("#log")).to_contain_text("reminder · Task “Pay rent” is due today", timeout=8000)
        _say(page, "briefing")
        expect(page.locator("#ans h2")).to_have_text("Briefing")
        expect(page.locator("#ans")).to_contain_text("Pay rent")
        assert not page.errors
        browser.close()


VOICE_DOUBLES = """
window.__spoken = [];
window.__transcripts = [];
class FakeRecognition {  // test double for the browser speech API; everything after it is real
  start() { setTimeout(() => { const t = window.__transcripts.shift();
    if (t) this.onresult({results: [[{transcript: t}]]}); this.onend(); }, 50); }
  stop() { this.onend(); } abort() { this.onend(); }
}
window.SpeechRecognition = FakeRecognition;
const realSpeak = speechSynthesis.speak.bind(speechSynthesis);
speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => u.onend && u.onend(), 10); };
"""


def test_voice_command_completes_a_real_approved_action(hub, tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import ecosystem, preferences
    from test_local_api import fake_provider
    fake_provider(tmp_path, monkeypatch, output="voice task output")
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (pid == "openjarvis", False))
    preferences.add_project(str(tmp_path), "demo")
    preferences.use_project("demo")
    from jarvis_hub import voice_tts
    voice_tts.update_settings({"voice": "browser"})  # the stand-in speech synthesiser records what is said
    with sync_playwright() as api:
        browser = _browser(api)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/") else route.abort())
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        page.add_init_script(VOICE_DOUBLES)
        # This test covers the browser-recogniser fallback, used when no local engine is installed.
        page.route("**/v1/voice/status", lambda route: route.fulfill(json={**route.fetch().json(), "available": False}))
        page.on("dialog", lambda d: d.accept())  # one-time consent for the browser speech service
        page.goto(f"{hub.origin}/hq#token={hub.token}")
        _ready(page)
        _say(page, "unmute")
        page.evaluate("window.__transcripts.push('run analyse the repository')")
        page.get_by_role("button", name="Push to talk").click()
        expect(page.locator("#ans h2")).to_have_text("Approve agent task")
        page.get_by_role("button", name="Approve and run").click()
        expect(page.locator("#ans h2")).to_have_text("Agent task · succeeded", timeout=15000)
        expect(page.locator("#ans")).to_contain_text("voice task output")
        _eventually(page, lambda: "Task finished." in page.evaluate("window.__spoken"))
        spoken = page.evaluate("window.__spoken")
        assert "This needs your approval before anything runs." in spoken
        assert not page.errors
        browser.close()


def test_system_tab_shows_live_agents_providers_and_saves_automation(hub, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import hq_reminders
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        page.get_by_role("button", name="System").click()
        expect(page.locator("#board")).to_contain_text("Providers", timeout=8000)
        expect(page.locator("#board")).to_contain_text("OpenJarvis")
        expect(page.locator("#board")).to_contain_text("No tasks recorded yet.")
        page.get_by_label("Reminders").check()
        page.get_by_label("Quiet from (hour)").fill("21")
        page.get_by_label("Quiet from (hour)").press("Tab")
        _eventually(page, lambda: hq_reminders.settings()["enabled"] and hq_reminders.settings()["quiet_start"] == 21)
        # Voice settings: the panel names the voice really in use and saves to the server.
        from jarvis_hub import voice_tts
        expect(page.locator("#vstate")).to_contain_text("Active voice: " + voice_tts.status()["label"])
        expect(page.locator("#vstate")).not_to_contain_text("Exact Amelia")  # no cloud voice is configured here
        expect(page.locator("#vstate")).to_contain_text("Preferred: Kokoro — Heart (af_heart)")
        expect(page.locator("#kstate")).to_contain_text("Kokoro is not installed. Run scripts/setup_kokoro.sh")
        expect(page.get_by_role("button", name="Stop speech")).to_be_visible()
        # With Kokoro installed the same panel says so, offers its voices, and stays inside the System tab.
        monkeypatch.setattr(voice_tts, "kokoro_engine", lambda: (voice_tts.Path("/py"), voice_tts.Path("/m.onnx"), voice_tts.Path("/v.bin")))
        monkeypatch.setattr(voice_tts, "kokoro_voices", lambda: ("af_bella", "af_heart"))
        page.get_by_role("button", name="Home").click()
        page.get_by_role("button", name="System").click()
        expect(page.locator("#vstate")).to_contain_text("Active voice: Kokoro — Heart (af_heart) · local processing · no API key required · no monthly character quota · no subscription required", timeout=8000)
        expect(page.locator("#kstate")).to_contain_text("Kokoro-82M v1.0")
        expect(page.locator("#kstate")).to_contain_text("works offline")
        expect(page.get_by_label("Voice provider")).to_have_value("kokoro")
        page.get_by_label("Kokoro voice").select_option("af_bella")
        _eventually(page, lambda: voice_tts.settings()["kokoro_voice"] == "af_bella")
        expect(page.locator("#vstate")).to_contain_text("Kokoro — Bella (af_bella)")
        page.get_by_label("Kokoro voice").select_option("af_heart")
        _eventually(page, lambda: voice_tts.settings()["kokoro_voice"] == "af_heart")
        assert page.locator("#nav button").count() == 9 and page.locator("header a").count() == 0  # no new tabs or header items
        monkeypatch.setattr(voice_tts, "kokoro_engine", lambda: None)
        monkeypatch.setattr(voice_tts, "kokoro_voices", lambda: ())
        page.get_by_role("button", name="Home").click()
        page.get_by_role("button", name="System").click()
        page.get_by_label("Speaking speed").fill("1.5")
        _eventually(page, lambda: voice_tts.settings()["rate"] == 1.5)
        page.get_by_label("Fallback voice").select_option("none")
        _eventually(page, lambda: voice_tts.settings()["fallback"] == "none")
        expect(page.locator("#vstate")).to_contain_text("Active voice: Unavailable")
        # The key is saved on the server only: not in the page, not in browser storage, not in the reply.
        page.get_by_label("ElevenLabs API key").fill("sk_browser_secret_1234")
        page.get_by_label("Amelia voice ID").fill("abc123")
        page.get_by_role("button", name="Save key and voice ID").click()
        _eventually(page, lambda: voice_tts.status()["amelia"]["has_key"] and voice_tts.status()["amelia"]["voice_id"] == "abc123")
        expect(page.get_by_label("ElevenLabs API key")).to_have_value("")
        assert "sk_browser_secret" not in page.evaluate("JSON.stringify([localStorage, sessionStorage]) + document.documentElement.outerHTML")
        expect(page.locator("#vstate")).not_to_contain_text("Exact Amelia")  # saved is not the same as allowed or confirmed
        page.get_by_role("button", name="Test connection").click()
        expect(page.locator("#vtest")).to_contain_text("Test failed", timeout=8000)  # no network here: said plainly
        page.get_by_label("Cloud characters per day").fill("1000")
        page.get_by_label("Cloud characters per day").press("Tab")
        _eventually(page, lambda: voice_tts.settings()["cloud_limit"] == 1000)
        page.get_by_role("button", name="Clear phrase cache").click()
        page.once("dialog", lambda d: d.dismiss())  # declining the cloud-speech warning changes nothing
        page.get_by_label("Allow cloud speech").click()
        page.wait_for_timeout(300)
        assert voice_tts.settings()["cloud"] is False
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not page.errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_TTS_TEST") != "1", reason="Enable with ECOSYSTEM_TTS_TEST=1 and the local voice")
def test_typed_command_is_spoken_interrupted_and_yields_to_another_speaker(hub):
    """Real Piper audio decoded and played by Chromium. Only the loudspeaker is not observed."""
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import voice_tts
    voice_tts.update_settings({"voice": "local"})
    long_text = "This is a long spoken reply. " * 12
    with sync_playwright() as api:
        browser = api.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        page = _open(browser, hub)
        assert page.evaluate("voice.speaking") is False  # the greeting on load is shown, not spoken
        with page.expect_response(lambda r: r.url.endswith("/v1/voice/speak")) as spoken:
            _say(page, "unmute")  # the reply "Voice replies on." is spoken
        assert spoken.value.status == 200 and spoken.value.headers["x-voice"] == "local"
        assert spoken.value.headers["content-type"] == "audio/wav" and len(spoken.value.body()) > 20000
        expect(page.locator("#mode")).to_have_text("Speaking", timeout=5000)
        expect(page.locator("#mode")).not_to_have_text("Speaking", timeout=8000)  # ends by itself
        # Escape interrupts at once.
        page.evaluate("t => { voice.speak(t) }", long_text)
        _eventually(page, lambda: page.evaluate("voice.playing") is True, 40)
        page.keyboard.press("Escape")
        expect(page.locator("#mode")).not_to_have_text("Speaking", timeout=500)
        # Another speaker (DO.IT) takes over: this window goes quiet without being asked.
        page.evaluate("t => { voice.speak(t) }", long_text)
        _eventually(page, lambda: page.evaluate("voice.playing") is True, 40)
        voice_tts.speak("DO.IT speaking now.", "doit")
        expect(page.locator("#mode")).not_to_have_text("Speaking", timeout=3000)
        assert page.evaluate("voice.playing") is False
        # Mute is enforced by the server for every client.
        voice_tts.update_settings({"enabled": False})
        expect(page.get_by_role("button", name="Voice off")).to_be_visible(timeout=3000)
        with pytest.raises(voice_tts.SpeechError):
            voice_tts.speak("still muted", "doit")
        assert not page.errors
        browser.close()


def test_command_centre_runs_a_multi_step_workflow(hub, tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_hq_workflows import agent as _agent_fixture  # noqa: F401
    import test_hq_workflows as twf
    ag = twf.agent.__wrapped__(tmp_path, monkeypatch)
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        _say(page, "Write regression tests for the parser, fix bugs and document the API")
        expect(page.locator("#ans h2")).to_have_text("Workflow · planned", timeout=10000)
        expect(page.locator("#ans")).to_contain_text("implement")
        expect(page.locator("#ans")).to_contain_text("writes files")
        assert not twf.calls(ag)
        page.get_by_role("button", name="Approve plan").click()
        for step in ("implement", "tests", "docs"):
            page.get_by_role("button", name="Approve step " + step).click(timeout=20000)
        expect(page.locator("#ans h2")).to_have_text("Workflow · succeeded", timeout=20000)
        expect(page.locator("#log")).to_contain_text("workflow · finished")
        expect(page.locator("#ans")).to_contain_text("satisfied · 5 of 5 steps supported by recorded evidence")
        assert len([c for c in twf.calls(ag) if "start" in c]) == 5
        page.wait_for_timeout(600)  # the 0.4 s state-change glitch animation shifts the app by a few pixels
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not page.errors
        browser.close()


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_ASR_TEST") != "1", reason="Needs the local whisper.cpp engine")
def test_local_microphone_pipeline_with_real_audio(hub):
    """Chromium feeds a real recording in as the microphone. getUserMedia, recording, VAD,
    WAV encoding and whisper.cpp are all real; only the physical microphone is replaced."""
    from pathlib import Path
    from playwright.sync_api import expect, sync_playwright
    audio = Path(__file__).parent / "data" / "audio" / "jfk.wav"
    with sync_playwright() as api:
        browser = api.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                            f"--use-file-for-fake-audio-capture={audio}", "--autoplay-policy=no-user-gesture-required"])
        context = browser.new_context(permissions=["microphone"])
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        page.goto(f"{hub.origin}/hq#token={hub.token}")
        _ready(page)
        page.get_by_role("button", name="Push to talk").click()
        expect(page.locator("#mode")).to_have_text("Listening", timeout=5000)
        expect(page.locator("#log")).to_contain_text("heard · ", timeout=60000)
        assert "fellow americans" in page.locator("#log").text_content().lower()
        assert not page.errors
        browser.close()


def test_old_browser_mute_is_carried_over_and_graph_works_from_the_keyboard(hub):
    from playwright.sync_api import expect, sync_playwright
    from jarvis_hub import voice_tts
    hq_store.save_state([{"id": "p1", "k": "project", "t": "Orbit 27", "d": "", "st": 1}], None, 0)
    with sync_playwright() as api:
        browser = _browser(api)
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/") else route.abort())
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        # Someone who muted the earlier, browser-only voice switch stays muted after the upgrade.
        page.add_init_script("if(!sessionStorage.getItem('seeded')){sessionStorage.setItem('seeded','1');localStorage.setItem('jarvis-voice','off')}")
        page.goto(f"{hub.origin}/hq#token={hub.token}")
        _ready(page)
        expect(page.get_by_role("button", name="Voice off")).to_be_visible()
        _eventually(page, lambda: voice_tts.status()["saved"] and voice_tts.settings()["enabled"] is False)
        assert page.evaluate("localStorage.getItem('jarvis-voice')") is None
        # Knowledge graph without a pointer: step through nodes, hear each one, clear, fit.
        # The graph is redrawn when the saved memories and projects arrive. Hold that answer until the
        # keyboard is in use: the redraw must keep the focus and the last announcement.
        held = []
        page.route(hub.origin + "/v1/projects", lambda route: held.append(route))
        page.locator("#nav button", has_text="Graph").click()
        graph = page.locator("#kg")
        graph.focus()
        seen = []
        for _ in range(3):
            page.keyboard.press(".")
            seen.append(page.locator(".gwrap .sr").text_content())
        _eventually(page, lambda: held)
        page.evaluate("document.querySelector('#kg').dataset.old = '1'")
        held[0].continue_()
        expect(page.locator("#kg[data-old]")).to_have_count(0)  # redrawn with the real data
        expect(graph).to_be_focused()
        expect(page.locator(".gwrap .sr")).to_have_text(seen[-1])
        for _ in range(5):
            page.keyboard.press(".")
            seen.append(page.locator(".gwrap .sr").text_content())
        assert any(text.startswith("Orbit 27. Building") for text in seen) and len(set(seen)) > 3, seen
        page.keyboard.press(",")
        assert page.locator(".gwrap .sr").text_content() == seen[-2]
        for key in ("ArrowLeft", "+", "-", "Home"):
            page.keyboard.press(key)
        page.keyboard.press("Escape")
        expect(page.locator(".gwrap .sr")).to_have_text("Selection cleared.")
        assert "full stop and comma step" in graph.get_attribute("aria-label")
        assert page.evaluate("document.activeElement.id") == "kg" and not page.errors
        browser.close()


def test_conversation_goes_to_the_model_and_never_opens_the_entry_popup(hub, fake_ollama):
    from playwright.sync_api import expect, sync_playwright
    called, _ = fake_ollama
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        before = hq_store.get_state()["items"]
        talk = ["Can you hear me", "hello", "How are you today?", "do you like music", "I'm tired today",
                "tell me a joke", "buy milk"]
        for n, text in enumerate(talk, 1):
            _say(page, text)
            _eventually(page, lambda: len(called) == n, timeout=20)
            expect(page.locator("#say")).to_contain_text("hello world", timeout=15000)  # the model's own words
            expect(page.locator("#mode")).not_to_have_text("Thinking", timeout=15000)
            assert page.locator("#chat").is_hidden(), text
        # One conversation: the model is sent the earlier turns.
        assert [m["content"] for m in called[-1]["messages"] if m["role"] == "user"] == talk
        assert hq_store.get_state()["items"] == before  # talking never files anything
        assert page.locator("#log p", has_text="> tell me a joke").count() == 1
        # A double Enter is one request.
        page.locator("#in").fill("what is your name")
        page.locator("#in").press("Enter")
        page.locator("#in").fill("what is your name")
        page.locator("#in").press("Enter")
        _eventually(page, lambda: len(called) == len(talk) + 1, timeout=20)
        expect(page.locator("#mode")).not_to_have_text("Thinking", timeout=15000)
        page.wait_for_timeout(1000)
        assert len(called) == len(talk) + 1
        assert page.locator("#log p", has_text="> what is your name").count() == 1
        # A tracker question is answered from the tracker, not by the model.
        _say(page, "what is due this week?")
        expect(page.locator("#ans")).to_contain_text("Coming up")
        # An explicit request still drafts an entry: no type question, and nothing saved before the user agrees.
        _say(page, "remind me to call mom tomorrow")
        chat = page.locator("#chat")
        expect(chat).to_be_visible()
        expect(chat).not_to_contain_text("what is this")
        assert hq_store.get_state()["items"] == before
        chat.get_by_role("button", name="No time", exact=True).click()
        expect(chat).to_contain_text("Type: Planner")
        chat.get_by_role("button", name="Save", exact=True).click()
        _eventually(page, lambda: [i["t"] for i in hq_store.get_state()["items"]][len(before):] == ["call mom"])
        assert len(called) == len(talk) + 1
        assert not page.errors
        browser.close()


def test_model_failure_is_reported_in_words_not_as_a_popup(hub, fake_ollama):
    from playwright.sync_api import expect, sync_playwright
    fake_ollama[1][:] = [{"error": "boom"}]
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        _say(page, "Can you hear me")
        expect(page.locator("#say")).to_contain_text("Local response failed", timeout=15000)
        assert page.locator("#chat").is_hidden()
        expect(page.locator("body")).to_have_attribute("data-link", "ok")  # the dashboard itself is fine
        browser.close()


def test_theme_stays_blue_in_every_state_and_a_rejected_token_is_named(hub):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        palette = "(()=>{const s=getComputedStyle(document.body);return [s.getPropertyValue('--c').trim(),s.getPropertyValue('--c2').trim()]})()"
        for name in ("Listening", "Thinking", "Speaking", "Executing", "Focus", "Error", "Disconnected", "Standby"):
            page.evaluate("n=>core(n)", name)
            expect(page.locator("#mode")).to_have_text(name)
            assert page.evaluate(palette) == ["#1fa8ff", "#2f5bff"], name
            assert page.evaluate("getComputedStyle(document.querySelector('.app')).filter") == "none"
        page.evaluate("core('Error')")  # red is only the small state word
        assert page.evaluate("getComputedStyle(document.querySelector('#mode')).color") == "rgb(255, 92, 122)"
        stale = browser.new_page()
        stale.goto(f"{hub.origin}/hq#token={'x' * 43}")
        expect(stale.locator("#mode")).to_have_text("Session expired", timeout=15000)
        expect(stale.locator("#say")).to_contain_text("JARVIS was restarted")
        assert stale.evaluate(palette) == ["#1fa8ff", "#2f5bff"]
        browser.close()


def test_speech_starts_at_the_first_clause_of_a_long_unfinished_sentence(hub):
    import json
    from playwright.sync_api import sync_playwright
    with sync_playwright() as api:
        browser = _browser(api)
        page = _open(browser, hub)
        asked = []
        def speak(route):
            asked.append(json.loads(route.request.post_data)["text"])
            route.fulfill(status=503, content_type="application/json", body='{"error":"no voice in this test"}')
        page.route(hub.origin + "/v1/voice/speak", speak)
        page.evaluate("voice.sp.active = 'local'; voice.on = true; voice.sp.settings.auto = true; "  # a server voice, whatever this machine has
                      "window.feed = voice.stream(); feed.push('Short start, no clause yet')")
        page.wait_for_timeout(300)
        assert asked == []  # too little text to be worth speaking
        text = "The sky appears blue because sunlight interacts with the atmosphere, scattering the shorter wavelengths much more"
        page.evaluate("t => feed.push(t)", text)
        _eventually(page, lambda: asked)
        assert asked[0] == "The sky appears blue because sunlight interacts with the atmosphere,"
        browser.close()
