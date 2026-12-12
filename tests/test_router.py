import json

from jarvis_hub import analyze_task, build_plan, recommend, run_plan
from jarvis_hub.profiles import load_profiles

UP = {"openjarvis": lambda: True, "claude_code_fcc": lambda: True,
      "freebuff": lambda: True, "desktop_assistant": lambda: None}


def best(task, probes=UP):
    return recommend(task, probes=probes).best.profile.id


def test_refactor_goes_to_coding_agent():
    assert best("refactor the auth module across the repo and fix the failing tests") == "claude_code_fcc"


def test_desktop_goes_to_doit():
    assert best("open YouTube and play some music") == "desktop_assistant"


def test_research_goes_to_openjarvis():
    assert best("research and compare note-taking apps, summarise the pros and cons") == "openjarvis"


def test_sensitive_code_demotes_hosted_platforms():
    rec = recommend("fix the bug in our confidential billing code with the api key in it", probes=UP)
    ids = [s.profile.id for s in rec.ranked]
    assert rec.analysis.sensitive and ids.index("openjarvis") < ids.index("freebuff")


def test_unavailable_platform_is_flagged():
    rec = recommend("implement a new endpoint and write tests", probes=dict(UP, claude_code_fcc=lambda: False))
    fcc = next(s for s in rec.ranked if s.profile.id == "claude_code_fcc")
    assert fcc.available is False and any("not detected" in w for w in fcc.warnings)


def test_render_has_pros_cons_recommendation():
    text = recommend("implement a parser", probes=UP).render()
    assert "**Pros**" in text and "**Cons**" in text and "**Recommendation:**" in text


def test_json_output_is_serialisable():
    d = recommend("fix a bug", probes=UP).to_dict()
    assert json.loads(json.dumps(d))["best"] in d["ranking"][0]["id"]


def test_empty_match_defaults_to_quick_chat():
    assert "quick_chat" in analyze_task("hmm").needs


def test_probe_exception_is_unknown():
    def boom():
        raise RuntimeError("x")
    rec = recommend("fix a bug", probes=dict(UP, freebuff=boom))
    assert next(s for s in rec.ranked if s.profile.id == "freebuff").available is None


def test_overrides_file(tmp_path):
    f = tmp_path / "o.json"
    f.write_text(json.dumps({"freebuff": {"caps": {"private": 0.9, "bogus": 1}}, "nope": {}}))
    p = load_profiles(f)
    assert p["freebuff"].caps["private"] == 0.9 and "bogus" not in p["freebuff"].caps


def test_bad_overrides_file_is_ignored(tmp_path):
    f = tmp_path / "o.json"
    f.write_text("{not json")
    assert load_profiles(f).keys() == load_profiles().keys()


def test_plans_are_argv_lists_and_handoff_has_none():
    assert build_plan("desktop_assistant", "open gmail").argv is None
    plan = build_plan("claude_code_fcc", "x; rm -rf /")
    assert plan.argv == ["fcc-claude", "-p", "x; rm -rf /"] and not plan.verified
    assert build_plan("openjarvis", "hi").argv == ["jarvis", "ask", "hi"]


def test_run_plan_missing_binary_and_bad_cwd(tmp_path):
    plan = build_plan("claude_code_fcc", "hi")
    plan.argv[0] = "definitely-not-a-real-binary-xyz"
    assert "not found" in run_plan(plan).note
    plan2 = build_plan("openjarvis", "hi")
    plan2.argv = ["python3", "-c", "print(1)"]
    assert "does not exist" in run_plan(plan2, cwd=str(tmp_path / "nope")).note


def test_run_plan_executes_and_captures_output(tmp_path):
    plan = build_plan("openjarvis", "hi")
    plan.argv = ["python3", "-c", "print('hello')"]
    res = run_plan(plan, cwd=str(tmp_path))
    assert res.ok and res.output.strip() == "hello"


def test_invalid_profile_fields_are_ignored(tmp_path):
    path = tmp_path / "profiles.json"
    for doc in [b'[]', b'[1]', b'{"freebuff":{"caps":[],"pros":3}}', b'{"freebuff":{"caps":{"coding":true}}}', b'\xff']:
        path.write_bytes(doc)
        assert load_profiles(path) == load_profiles()
