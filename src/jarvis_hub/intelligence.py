"""One shared local intelligence pipeline for every JARVIS surface.

The dashboard, EMO companion clients, planner grounding and CLI all need the
same deterministic pre-processing before a language model is called:

1. normalise the user's wording without erasing meaning;
2. resolve common references and corrections against recent turns;
3. classify the request intent;
4. retrieve only relevant local memory, project and deadline context;
5. classify privacy and decide which model/provider is allowed;
6. describe the permitted action (chat, planner, command or approval-gated tool);
7. verify the completed answer before it is reported as successful.

This module is intentionally dependency-light and local-only. It never sends
data anywhere; model calls stay in the existing transport modules.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

from jarvis_hub import model_router

MAX_QUERY = 4096

# Safe, common shorthand/typo fixes used only for deterministic matching.
# The original text is always preserved for the model and for audit metadata.
_SHORTHAND = {
    "u": "you", "ur": "your", "im": "i am", "ive": "i have",
    "dont": "do not", "doesnt": "does not", "didnt": "did not", "cant": "cannot",
    "wont": "will not", "isnt": "is not", "wasnt": "was not", "werent": "were not",
    "wat": "what", "wht": "what", "hw": "how", "wen": "when", "wer": "where",
    "pls": "please", "plz": "please", "thx": "thanks", "tmrw": "tomorrow",
    "tmr": "tomorrow", "yday": "yesterday", "bday": "birthday", "wanna": "want to",
    "gonna": "going to", "gotta": "got to", "kinda": "kind of", "prolly": "probably",
    "def": "definitely", "recieve": "receive", "seperate": "separate",
    "occured": "occurred", "adress": "address", "teh": "the", "taht": "that",
    "wroking": "working", "proejct": "project", "deadines": "deadlines",
    "deadliens": "deadlines", "memroy": "memory", "settigns": "settings",
    "scren": "screen", "voise": "voice", "javasript": "javascript", "pyhton": "python",
}
_WORD = re.compile(r"[A-Za-z']+")
_ANAPHORA = re.compile(r"\b(?:it|its|that|this|those|these|them|they|their|same|there|one)\b", re.I)
_CORRECTION = re.compile(
    r"^\s*(?:actually\b|instead\b|no[,.!]?\s*(?:i meant\b|i mean\b|not\b|use\b|make\b)|"
    r"sorry[,.!]?\s*(?:i meant\b|i mean\b)|i meant\b|correction\b[:\s]?|rather\b|"
    r"change\s+(?:it|that)\s+to\b|make\s+(?:it|that)\b|use\b.*\binstead\b)", re.I)
_SHORT_FOLLOWUP = re.compile(
    r"^\s*(?:and|also|then|what about|how about|why|why not|more|continue|go on|"
    r"what else|try again|again|ok+|okay|yes|yeah|no|nope|sure|thanks?|thank you)\b[\s.!?]*$", re.I)

_INTENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("identity", re.compile(r"\b(?:which|what)\s+(?:ai\s+|language\s+|llm\s+)?(?:model|llm)\b|"
                            r"\bwho\s+(?:made|developed|created|built|trained)\s+you\b|"
                            r"\b(?:what|which)\s+voice\b|\bare you\s+(?:local|offline|online|using)\b", re.I)),
    ("command", re.compile(r"^\s*/?(?:continuity|proactive)\s+(?:on|off|status|clear)\b|^\s*/(?:agents|models|tasks|workflows|projects|history|status|doctor|memory|help|settings)\b", re.I)),
    ("memory_recall", re.compile(r"\b(?:what do you (?:remember|know)|do you remember|recall|saved memory|my memor(?:y|ies))\b", re.I)),
    ("memory_save", re.compile(r"\b(?:remember|note that|save (?:this|that)|keep in mind|don'?t forget)\b", re.I)),
    ("deadline", re.compile(r"\b(?:deadline|deadlines|due date|due dates|overdue|submit|submission|last date|schedule|calendar|remind me|upcoming|due)\b", re.I)),
    ("screen", re.compile(r"\b(?:screen|screenshot|on my display|this window|visible (?:on|in) (?:my )?screen|ocr|read the screen)\b", re.I)),
    ("planner", re.compile(r"\b(?:plan|plan my|prioriti[sz]e|organi[sz]e|roadmap|steps?|break down|to-?do|task list)\b", re.I)),
    ("agent_action", re.compile(r"\b(?:(?:write)\b.*\b(?:file|folder|directory|script|test|tests)\b|"
                                r"(?:open|launch|run|execute|install|click|type|copy|move|rename|delete|create|edit|fix|refactor|build|deploy|commit|push)\b.*\b(?:file|folder|directory|repo|project|app|window|browser|terminal|command|script|code|test|tests|button|server|agent|task|report|docs|document|it)\b|"
                                r"\b(?:take a screenshot|delete file|run command)\b)", re.I)),
    ("project_status", re.compile(r"\b(?:my projects?|project status|status of|how is .* going|repo(?:sitory)?|git status|branch|tests? (?:pass|fail)|build)\b", re.I)),
    ("coding", re.compile(r"\b(?:write|debug|fix|refactor|implement|explain)\b.*\b(?:code|function|class|program|python|java|javascript|c\+\+|sql|api|algorithm|bug|error|stack trace)\b|\b(?:stack trace|error mean)\b", re.I)),
    ("reasoning", re.compile(r"\b(?:solve|calculate|derive|prove|compare|analy[sz]e|evaluate|optimi[sz]e|why|how does|what is the (?:time|space) complexity)\b|"
                             r"\b(?:math|physics|chemistry|biology|statistics|probability|aptitude|reasoning)\b", re.I)),
    ("greeting", re.compile(r"^\s*(?:hi|hello|hey|good (?:morning|afternoon|evening)|thanks?|thank you)\b[\s!.?]*$", re.I)),
)


def normalize(text: str) -> str:
    """Return a deterministic, conservative normalisation for matching.

    It keeps symbols relevant to code/maths and does not rewrite the model
    prompt. Handles unicode compatibility forms, smart punctuation, repeated
    whitespace and common English shorthand/typos.
    """
    if not isinstance(text, str):
        return ""
    value = unicodedata.normalize("NFKC", text).strip()[:MAX_QUERY]
    value = (value.replace("\u2019", "'").replace("\u2018", "'")
             .replace("\u201c", '"').replace("\u201d", '"')
             .replace("\u2013", "-").replace("\u2014", "-"))
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    # Two common shorthand phrases need context; a lone "r" may be a variable.
    value = re.sub(r"\bu\s+r\b", lambda m: "You are" if m.group(0)[:1].isupper() else "you are", value, flags=re.I)
    value = re.sub(r"\br\s+u\b", lambda m: "Are you" if m.group(0)[:1].isupper() else "are you", value, flags=re.I)
    value = re.sub(r"\bhow\s+r\s+you\b", "how are you", value, flags=re.I)

    def fix(match: re.Match[str]) -> str:
        word = match.group(0)
        lower = word.lower()
        if lower in _SHORTHAND:
            replacement = _SHORTHAND[lower]
            if word[:1].isupper() and replacement:
                return replacement[:1].upper() + replacement[1:]
            return replacement
        return word

    return _WORD.sub(fix, value)


def classify_intent(normalized: str) -> dict:
    """Deterministic intent labels from normalised text (no model call)."""
    text = normalized or ""
    labels = [name for name, pattern in _INTENTS if pattern.search(text)]
    if not labels:
        if "?" in text:
            labels = ["question"]
        elif len(text.split()) <= 3:
            labels = ["short"]
        else:
            labels = ["chat"]
    primary = labels[0]
    return {"primary": primary, "labels": labels[:6],
            "action_like": any(x in labels for x in ("screen", "agent_action")),
            "memory_writable": any(x in labels for x in ("memory_save", "memory_recall"))}


def _previous_exchange(previous: Iterable[dict] | None, sid: str | None = None) -> dict | None:
    rows = [t for t in (previous or []) if isinstance(t, dict) and not t.get("local_control")]
    for turn in reversed(rows):
        if turn.get("state") in (None, "succeeded") and isinstance(turn.get("input"), str) and turn["input"].strip():
            return turn
    return None


def resolve_references(text: str, normalized: str, previous: Iterable[dict] | None = None) -> dict:
    """Resolve pronouns and corrections using recent turns, for retrieval only.

    Returns the original and a retrieval query. It never appends untrusted
    prior text to the visible prompt; callers decide whether to include it.
    """
    prior = _previous_exchange(previous)
    if not prior:
        return {"resolved": False, "kind": "none", "query": normalized, "references_turn": None}
    prev_input = str(prior.get("input") or "").strip()
    prev_output = str(prior.get("output") or "").strip()
    if not prev_input:
        return {"resolved": False, "kind": "none", "query": normalized, "references_turn": None}
    kind = "none"
    if _CORRECTION.search(normalized):
        kind = "correction"
    elif _SHORT_FOLLOWUP.fullmatch(normalized):
        kind = "followup"
    elif _ANAPHORA.search(normalized) and len(normalized.split()) <= 24:
        kind = "anaphora"
    if kind == "none":
        return {"resolved": False, "kind": kind, "query": normalized, "references_turn": prior.get("id")}
    context = prev_input[:400]
    # For corrections, the old answer is useful context too but kept bounded.
    if kind == "correction" and prev_output:
        context += " | previous answer: " + prev_output[:300]
    query = f"{normalized} [context: {context}]"
    return {"resolved": True, "kind": kind, "query": query[:MAX_QUERY],
            "references_turn": prior.get("id")}


def retrieve_memory(query: str, project: str | None, *, temporary: bool = False) -> tuple[str, list[str]]:
    """Relevant saved-memory reference, local only, explicit or policy-gated."""
    if temporary or not isinstance(query, str) or not query.strip():
        return "", []
    from jarvis_hub import memory
    return memory.recall_for_chat(query, project)


def retrieve_grounding(text: str, previous: Iterable[dict] | None = None) -> tuple[str, dict]:
    """Local project/deadline grounding. Never scans or invents personal data."""
    try:
        from jarvis_hub import continuity, preferences
        settings = preferences.load()
        items = None
        intent = classify_intent(normalize(text))
        if any(x in intent["labels"] for x in ("deadline", "planner", "project_status")):
            from jarvis_hub import hq_store
            items = hq_store.get_state()["items"]
        ref = continuity.grounding(text, settings, items)
        result = {"grounded": bool(ref), "project": settings.get("project"), "items": len(items or [])}
        return ref, result
    except Exception:
        return "", {"grounded": False, "project": None, "items": 0}


def _project_intel(text: str, normalized: str) -> dict:
    """Optional safe project graph summary; disabled if module unavailable."""
    try:
        from jarvis_hub import projects_intel
        return projects_intel.query(normalized)
    except Exception:
        return {"matched": [], "summary": ""}


def process(
    text: str,
    *,
    previous: Iterable[dict] | None = None,
    use_memory: bool = False,
    temporary: bool = False,
    project: str | None = None,
    screenshot: bool = False,
    transport: str = "local_chat",
) -> dict:
    """Run the deterministic pre-model pipeline and return structured metadata.

    ``transport='local_chat'`` guarantees the actual answer transport remains
    local even if a cloud route is otherwise permitted by settings; this is
    recorded explicitly rather than claiming a cloud model was used.
    """
    normalized = normalize(text)
    intent = classify_intent(normalized)
    references = resolve_references(text, normalized, previous)
    privacy = model_router.classify(text)
    route = model_router.route(text, screenshot=screenshot, memory=use_memory)
    if transport == "local_chat" and not route.get("local"):
        # The dashboard chat path is deliberately local-only. Do not claim a
        # cloud provider answered when this transport cannot call it.
        route = {
            **route,
            "provider": "ollama", "provider_name": "Ollama",
            "local": True, "fallback": None,
            "why": "Local chat transport is local-only; cloud route was not used.",
        }
    memory_ref = ""
    memory_ids: list[str] = []
    if use_memory and not temporary:
        memory_ref, memory_ids = retrieve_memory(references["query"], project, temporary=temporary)
    grounding, grounding_meta = retrieve_grounding(text, previous)
    intel = _project_intel(text, normalized)
    verification_plan = {"checks": ["non_empty"], "math": _simple_math(normalized)}
    return {
        "original": text,
        "normalized": normalized,
        "references": references,
        "intent": intent,
        "privacy": privacy,
        "route": {k: route.get(k) for k in ("provider", "provider_name", "model", "local", "why", "privacy", "mode")},
        "local_only": bool(route.get("local")),
        "memory": {"requested": bool(use_memory), "reference": memory_ref, "ids": memory_ids},
        "grounding": {"reference": grounding, **grounding_meta},
        "project_intel": intel,
        "verification": verification_plan,
        "transport": transport,
    }


_MATH_RE = re.compile(
    r"(?:what\s+is|what's|calculate|compute|solve|evaluate)?\s*"
    r"(-?\d+(?:\.\d+)?)\s*([+\-*/x×])\s*(-?\d+(?:\.\d+)?)\s*(?:=|\?)?\s*$", re.I)


def _simple_math(text: str) -> dict | None:
    match = _MATH_RE.fullmatch(text.strip())
    if not match:
        return None
    a, op, b = match.groups()
    try:
        x, y = float(a), float(b)
        if op == "+":
            result = x + y
        elif op == "-":
            result = x - y
        elif op in ("x", "×", "*"):
            result = x * y
        else:
            if y == 0:
                return None
            result = x / y
    except (ValueError, ZeroDivisionError):
        return None
    if result == int(result):
        result = int(result)
    else:
        result = round(result, 6)
    return {"expression": f"{a} {op} {b}", "expected": result}


def verify_answer(text: str, output: str, *, pipeline: dict | None = None) -> dict:
    """Cheap deterministic verification of a completed answer.

    This catches empty output and simple arithmetic contradictions. It does not
    pretend to verify external facts or actions.
    """
    issues: list[str] = []
    if not isinstance(output, str) or not output.strip():
        issues.append("empty_output")
    plan = (pipeline or {}).get("verification") or {}
    math = plan.get("math") or _simple_math(normalize(text))
    if math and isinstance(output, str):
        expected = str(math["expected"])
        # Accept integer/decimal formatting (for example 204 or 204.0).
        alt = expected + ".0" if "." not in expected else expected
        if not re.search(r"(?<![\d.])" + re.escape(expected) + r"(?!\d)(?!\.\d)", output) and alt not in output:
            issues.append("math_mismatch")
    return {"ok": not issues, "issues": issues, "checked": ["non_empty"] + (["math"] if math else [])}


__all__ = ["normalize", "classify_intent", "resolve_references", "retrieve_memory",
           "retrieve_grounding", "process", "verify_answer"]
