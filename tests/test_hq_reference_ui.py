"""Opt-in Chromium regression coverage for the integrated Command Centre design."""
import os

import pytest
from test_dashboard import hub, request  # noqa: F401


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_BROWSER_TEST") != "1",
                    reason="Enable with ECOSYSTEM_BROWSER_TEST=1 and installed Chromium")
def test_reference_dashboard_ui(hub):
    from playwright.sync_api import expect, sync_playwright

    for content in ("Evaluation memory for test cases", "I prefer local AI"):
        assert request(hub, "/v1/memory", "POST", {
            "content": content, "category": "fact", "scope": "global", "project": None
        })[0] == 201
    errors = []
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(
            executable_path=os.environ.get("ECOSYSTEM_CHROMIUM_EXECUTABLE") or None,
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(hub.origin + "/")
                   else route.abort())
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{hub.origin}/#token={hub.token}")
        expect(page.locator("body")).to_have_attribute("data-link", "ok")
        expect(page.locator("#boot")).to_have_count(0)
        expect(page.locator("#meters .mv-row")).to_have_count(4)
        # Empty task requests must never leave a floating "Nothing found" card.
        page.locator("#in").fill("list tasks")
        page.locator("#in").press("Enter")
        expect(page.locator("#ans")).to_be_hidden()
        expect(page.locator("#log")).to_contain_text("Planner: no results.")

        # Results and approvals use separate in-flow sections, not overlays.
        page.evaluate("answer('Planner', ['Example task'])")
        expect(page.locator("#inline-actions #ans")).to_be_visible()
        page.evaluate("panel('Approve example', el('p', 'Explicit approval required'))")
        expect(page.locator("#inline-actions #action")).to_be_visible()
        page.evaluate("answer('Planner', [])")
        expect(page.locator("#ans")).to_be_hidden()
        expect(page.locator("#action")).to_be_visible()
        page.locator("#action .x").click()
        page.evaluate("void inlineConfirm('Check permission')")
        expect(page.locator("#permission")).to_be_visible()
        page.locator("#permission").get_by_role("button", name="Cancel").click()
        expect(page.locator("#permission")).to_be_hidden()
        expect(page.locator("dialog")).to_have_count(0)
        assert page.locator("#inline-actions").evaluate("(e) => getComputedStyle(e).position === 'static'")
        expect(page.locator("#voice-toggle")).to_be_visible()
        expect(page.locator("#mic")).to_have_count(1)
        assert page.locator("#in").evaluate("(e) => e.tagName") == "TEXTAREA"
        page.locator("#quick-actions").click()
        page.get_by_role("button", name="New task", exact=True).click()
        expect(page.locator("#in")).to_have_value("task ")
        page.locator("#in").fill("task UI test tomorrow")
        expect(page.locator(".tags")).to_contain_text("task")
        page.locator("#in").press("Shift+Enter")
        assert "\n" in page.locator("#in").input_value()
        page.locator("#in").fill("")
        page.locator("#meters .mv-row").first.click()
        expect(page.locator(".app")).to_have_attribute("data-tab", "planner")
        page.locator("#quick").fill("Dashboard UI test tomorrow")
        page.locator(".quick button").click()
        expect(page.locator("#board")).to_contain_text("Dashboard UI test")
        # Real save, not a local demo state.
        page.locator("#board .open").filter(has_text="Dashboard UI test").first.click()
        expect(page.locator("#inline-actions #entry-editor")).to_be_visible()
        page.locator("#entry-editor").get_by_role("button", name="Cancel").click()
        expect(page.locator("#entry-editor")).to_be_hidden()
        page.wait_for_function("!saving")
        assert any(i["t"] == "Dashboard UI test" for i in request(hub, "/v1/hq")[1]["items"])
        for width, height in [(1440, 900), (1024, 768), (390, 844)]:
            page.set_viewport_size({"width": width, "height": height})
            for name, tab in [("Home","hq"),("Dashboard","dash"),("Graph","graph"),("Planner","planner"),
                              ("Agents","agent"),("Projects","project"),("Hackathons","hack"),
                              ("Internships","intern"),("Review","review"),("System","system")]:
                page.locator("#nav button").filter(has_text=name).click()
                expect(page.locator(".app")).to_have_attribute("data-tab", tab)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, width)
                assert page.locator("#f").evaluate("(e) => e.getBoundingClientRect().bottom <= innerHeight + 1")
                if name == "Graph":
                    expect(page.locator(".gx-tools")).to_be_visible()
                    expect(page.locator(".gx-tools button")).to_have_count(1)
                    expect(page.locator(".gx-tools button")).to_have_text("Reset view")
                    expect(page.locator(".gx-tools input[aria-label=\'Search nodes\']")).to_be_visible()
                    page.wait_for_function("G.real.memories.some(m => m.content === 'I prefer local AI')")
                    assert page.evaluate("workGraph().nodes.some(n => n.label === 'I prefer local AI')")
                    assert not page.evaluate("workGraph().nodes.some(n => n.label.startsWith('Evaluation memory'))")

                    # Scope wins over tags, registered repos belong under Projects,
                    # and unrelated global data never joins a project by substring.
                    assert page.evaluate("""() => {
                        const saved=G.real,oldItems=items;
                        try {
                            items=[{id:'tracker-demo',k:'project',t:'Demo',st:0,d:''}];
                            G.real={projects:[{name:'demo',exists:true},{name:'Lab',exists:true}],memories:[
                                {memory_id:'a',scope:'project',project:'DEMO',category:'fact',tags:['education'],content:'A project fact'},
                                {memory_id:'b',scope:'global',category:'fact',tags:['education'],content:'Study Demo at college'},
                                {memory_id:'c',scope:'global',category:'preference',tags:[],content:'A preference'},
                                {memory_id:'d',scope:'project',project:'Unregistered',category:'goal',tags:[],content:'A project goal'},
                                {memory_id:'e',scope:'global',category:'fact',tags:['privacy'],content:'A private fact'},
                                {memory_id:'f',scope:'global',category:'fact',tags:[],content:'Evaluation memory for testing'},
                            ]};
                            const g=workGraph(),has=(a,b)=>g.links.some(e=>e[0]===a&&e[1]===b);
                            return has('project','tracker-demo')&&!g.nodes.some(n=>n.id==='repo:demo')&&
                                has('tracker-demo','mem:a')&&has('topic:education','mem:b')&&
                                has('topic:preferences','mem:c')&&has('project','repo:lab')&&
                                has('project','repo:unregistered')&&has('repo:unregistered','mem:d')&&
                                has('topic:privacy','mem:e')&&!g.nodes.some(n=>n.id==='mem:f')&&
                                !has('me','repo:lab')&&!has('tracker-demo','mem:b')&&
                                g.links.every(e=>g.nodes.some(n=>n.id===e[0])&&g.nodes.some(n=>n.id===e[1]));
                        } finally {G.real=saved;items=oldItems}
                    }""")
                    page.locator("#kg").focus()
                    page.locator("#kg").press(".")
                    expect(page.locator(".gx-card")).to_be_visible()
                    assert page.evaluate("""() => {
                        const graph = document.querySelector('.gx-surface').getBoundingClientRect();
                        const detail = document.querySelector('.gx-card').getBoundingClientRect();
                        return detail.left >= graph.right - 1 || detail.top >= graph.bottom - 1;
                    }"""), "Graph details must not cover the canvas"
                    page.get_by_role("button", name="Close node details").click()
                    expect(page.locator(".gx-card")).not_to_be_visible()
        assert not errors
        browser.close()
