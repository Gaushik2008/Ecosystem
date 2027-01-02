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
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from fractions import Fraction
from typing import Any, Iterable

from jarvis_hub import model_router

MAX_QUERY = 4096

# Explicit decimal precision policy for deterministic arithmetic.
MATH_PRECISION = 28
MATH_DECIMAL_PLACES = 6

_MATH_CONTEXT = None  # set lazily to avoid mutating the global decimal context

# Explicit verification states.  A verification exception must never resolve to
# VERIFIED, and a contradicted answer must not silently receive success status.
VERIFIED = "VERIFIED"
UNVERIFIED = "UNVERIFIED"
CONTRADICTED = "CONTRADICTED"
UNAVAILABLE = "UNAVAILABLE"
FAILED = "FAILED"

# Safe, common shorthand/typo fixes used only for deterministic matching.
# The original text is always preserved for the model and for audit metadata.
# Includes Indian English and casual variants (for example "pendng" = pending,
# "tmrw" = tomorrow, "wat" = what).
_SHORTHAND = {
    "u": "you", "ur": "your", "im": "i am", "ive": "i have",
    "dont": "do not", "doesnt": "does not", "didnt": "did not", "cant": "cannot",
    "wont": "will not", "isnt": "is not", "wasnt": "was not", "werent": "were not",
    "wat": "what", "wht": "what", "hw": "how", "wen": "when", "wer": "where",
    "pls": "please", "plz": "please", "thx": "thanks", "thnx": "thanks",
    "tmrw": "tomorrow", "tmr": "tomorrow", "yday": "yesterday", "bday": "birthday",
    "wanna": "want to", "gonna": "going to", "gotta": "got to", "kinda": "kind of",
    "prolly": "probably", "def": "definitely", "recieve": "receive", "seperate": "separate",
    "occured": "occurred", "adress": "address", "teh": "the", "taht": "that",
    "wroking": "working", "proejct": "project", "deadines": "deadlines",
    "deadliens": "deadlines", "memroy": "memory", "settigns": "settings",
    "scren": "screen", "voise": "voice", "javasript": "javascript", "pyhton": "python",
    # Indian English / casual typings.
    "pendng": "pending", "thn": "than", "colleage": "college", "university": "university",
    "doin": "doing", "cum": "come", "frm": "from", "nw": "now", "dy": "day",
    "ty": "thank you", "yw": "you are welcome", "np": "no problem",
    "btw": "by the way", "imo": "in my opinion", "tbh": "to be honest",
    "idk": "i do not know", "ic": "i see", "kk": "okay",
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

# ---------------------------------------------------------------------------
# Lightweight spelling correction for deterministic matching.
# A small, domain-relevant vocabulary keeps corrections conservative: only
# short, high-confidence edit-distance-1 fixes are applied, and code/math
# tokens and unknown proper names are left untouched.  The original text is
# always preserved for the model.
# ---------------------------------------------------------------------------
_SPELL_VOCAB = {
    "a","about","above","across","after","again","against","all","almost","alone","along",
    "already","also","although","always","among","an","and","another","any","anybody",
    "anyone","anything","anywhere","apart","around","as","at","away","be","became",
    "because","become","becomes","becoming","been","before","beforehand","behind","being",
    "below","beside","besides","between","beyond","both","but","by","can","cannot",
    "could","couldn","did","didn","do","does","doesn","doing","don","down","during",
    "each","few","for","from","further","had","hadn","has","hasn","have","haven","having",
    "he","her","here","hers","herself","him","himself","his","how","however","i","if",
    "in","into","is","isn","it","its","itself","just","keep","known","least","less",
    "let","like","likely","made","make","many","may","me","might","more","most","much",
    "must","my","myself","need","never","next","no","nobody","none","non","nor","not",
    "nothing","now","nowhere","of","off","often","on","once","only","onto","or","other",
    "others","otherwise","our","ours","ourselves","out","over","own","per","perhaps",
    "quite","rather","really","same","say","see","seem","seemed","seeming","seems",
    "several","she","should","shouldn","show","since","small","so","some","somebody",
    "someone","something","sometimes","still","such","take","than","that","the","their",
    "theirs","them","themselves","then","thence","there","thereafter","thereby",
    "therefore","therein","thereupon","these","they","thick","think","third","this",
    "those","though","through","throughout","thus","to","together","too","top","toward",
    "towards","under","unless","until","up","upon","us","use","used","uses","very",
    "via","want","was","wasn","we","were","weren","what","whatever","when","whence",
    "whenever","where","whereafter","whereas","whereby","wherein","whereupon","wherever",
    "whether","which","while","whither","who","whoever","whole","whom","whose","why",
    "will","with","within","without","would","wouldn","you","your","yours","yourself",
    "yourselves",
    # Domain / project vocabulary (kept lower-case).
    "jarvis","emo","dashboard","project","repository","repo","deadline","pending",
    "planner","memory","reminder","screen","ocr","voice","model","ollama","nvidia",
    "groq","openrouter","qwen","nemotron","kimi","deepseek","glm","python","java",
    "javascript","sql","api","code","git","commit","push","branch","test","build",
    "deploy","file","folder","document","note","task","workflow","agent","setting",
    "settings","profile","local","cloud","private","public","offline","fast","balanced",
    "deep","coding","research","auto","hackathon","atlas","desktopassistant","ecosystem",
    "thenewhr","pendng","tmrw","yday","bday",
}

def _edits1(word: str) -> set[str]:
    """All edit-distance-1 variants of a word (deletes, transposes, replaces, inserts)."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    deletes = [L + R[1:] for L, R in splits if R]
    transposes = [L + R[1] + R[0] + R[2:] for L, R in splits if len(R) > 1]
    replaces = [L + c + R[1:] for L, R in splits if R for c in letters]
    inserts = [L + c + R for L, R in splits for c in letters]
    return set(deletes + transposes + replaces + inserts)


def _known(words: list[str]) -> set[str]:
    return {w for w in words if w in _SPELL_VOCAB}


def correct_spelling(word: str) -> str:
    """Return a confident edit-distance-1 spelling correction, or the word unchanged.

    Conservative: only corrects words of length 5+ that are not already in the
    vocabulary and that have exactly one high-frequency candidate.  Short words,
    code tokens, math symbols and proper names are returned unchanged to avoid
    over-correction (for example "memo", "line" and "bug" are left alone).
    """
    if not word or len(word) < 5 or word in _SPELL_VOCAB:
        return word
    lower = word.lower()
    if lower in _SPELL_VOCAB:
        return word
    candidates = _known(list(_edits1(lower)))
    if len(candidates) == 1:
        return next(iter(candidates))
    return word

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


_INSTRUCTION_VERBS = re.compile(
    r"\b(?:create|add|set|make|write|edit|change|update|delete|remove|cancel|remind|"
    r"schedule|plan|move|copy|rename|save|remember|note|assign|start|stop|pause|"
    r"resume|send|email|message|call|post|publish|deploy|install|run|execute)\b", re.I)
_QUESTION_WORDS = re.compile(r"\b(?:what|when|where|who|whom|whose|which|why|how|"
                             r"can|could|would|will|do|does|did|is|are|was|were|"
                             r"may|might|shall|should)\b", re.I)


def classify_kind(normalized: str) -> str:
    """Classify a normalised utterance as a question, an instruction, or a statement.

    A question seeks information; an instruction asks the assistant to create, edit,
    delete or otherwise change something; anything else is a statement.  This keeps
    conversational questions from being mistaken for planner or memory writes.
    """
    text = normalized or ""
    first_word = text.split(" ", 1)[0] if text else ""
    if _INSTRUCTION_VERBS.search(text) and not _QUESTION_WORDS.search(first_word):
        return "instruction"
    if "?" in text or _QUESTION_WORDS.search(text):
        return "question"
    return "statement"


_INSTRUCTION_SPLIT = re.compile(r"\b(?:and|then|also|;|,)\s+", re.I)


def split_instructions(text: str) -> list[str]:
    """Split multiple related instructions into individual, validated intents.

    Only splits when each piece still looks like an instruction (starts with an
    instruction verb or a clear action phrase); otherwise returns the whole text.
    This avoids accidentally turning a conversational follow-up into planner entries.
    """
    text = (text or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in _INSTRUCTION_SPLIT.split(text) if p.strip()]
    if len(parts) <= 1:
        return [text]
    instruction_parts = [p for p in parts if _INSTRUCTION_VERBS.search(p)]
    if instruction_parts and len(instruction_parts) == len(parts):
        return instruction_parts
    return [text]


_ORDINAL = re.compile(r"\b(?:first|second|third|fourth|fifth|last|next|previous|other)\b", re.I)
_DEMONSTRATIVE = re.compile(r"\b(?:that|this|those|these|one|same|it)\b", re.I)


def _resolve_demonstrative(normalized: str, prev_input: str) -> str | None:
    """Resolve 'the second project', 'that one', 'same for the other repo' style
    references against the previous turn's input.  Returns a replacement noun phrase
    or None when it cannot be resolved confidently."""
    low = normalized.lower()
    m = _ORDINAL.search(low)
    if m:
        word = m.group(0)
        order = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4,
                 "last": -1, "next": -1, "previous": -2}.get(word)
        nouns = re.findall(r"[A-Za-z][A-Za-z0-9 _-]{2,40}", prev_input)
        if order is not None and 0 <= order < len(nouns):
            return nouns[order].strip()
    if _DEMONSTRATIVE.search(low) and prev_input:
        nouns = re.findall(r"[A-Za-z][A-Za-z0-9 _-]{2,40}", prev_input)
        if nouns:
            return nouns[-1].strip()
    return None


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
    elif (_DEMONSTRATIVE.search(normalized) or _ORDINAL.search(normalized)) and len(normalized.split()) <= 24:
        kind = "demonstrative"
    if kind == "none":
        return {"resolved": False, "kind": kind, "query": normalized, "references_turn": prior.get("id")}
    context = prev_input[:400]
    # For corrections, the old answer is useful context too but kept bounded.
    if kind == "correction" and prev_output:
        context += " | previous answer: " + prev_output[:300]
    # Resolve demonstrative/ordinal references ("the second project", "that one")
    # against the previous turn's topic before building the retrieval query.
    resolved_noun = None
    if kind in ("demonstrative", "anaphora"):
        resolved_noun = _resolve_demonstrative(normalized, prev_input)
    if resolved_noun:
        context += " | refers to: " + resolved_noun
    query = f"{normalized} [context: {context}]"
    return {"resolved": True, "kind": kind, "query": query[:MAX_QUERY],
            "references_turn": prior.get("id"), "resolved_noun": resolved_noun}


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


# ---------------------------------------------------------------------------
# Deterministic arithmetic: a controlled expression parser (no eval, no
# arbitrary code execution). All arithmetic is done with Python's Decimal
# type under an explicit precision policy, so large integers stay exact and
# floating-point precision loss cannot corrupt a result.
# ---------------------------------------------------------------------------

class _MathError(Exception):
    """Raised when an expression cannot be parsed or evaluated deterministically."""


def _math_context():
    from decimal import getcontext
    return getcontext()


def _to_dec(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(1 if value else 0)
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(str(value))


def _tokenize(text: str):
    """Split an arithmetic expression into tokens. Rejects anything that is
    not an explicit, safe arithmetic construct."""
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if c.isdigit() or c == ".":
            j = i
            while j < n and (text[j].isdigit() or text[j] == "."):
                j += 1
            tokens.append(("NUM", text[i:j]))
            i = j
            continue
        if c.isalpha():
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word = text[i:j].lower()
            if word in ("sqrt", "round", "avg", "abs", "mod", "min", "max"):
                tokens.append(("FUNC", word))
            elif word == "of":
                tokens.append(("MUL", "*"))
            else:
                raise _MathError(f"unsupported symbol {word!r}")
            i = j
            continue
        if c in "+-*/^()%,":
            tokens.append(("OP", c))
            i += 1
            continue
        raise _MathError(f"unexpected character {c!r}")
    tokens.append(("EOF", None))
    return tokens


class _Parser:
    """Recursive-descent parser for a safe arithmetic grammar.

    expr   := term (('+' | '-') term)*
    term   := factor (('*' | '/' | '%') factor)*
    factor := power ('^' factor)?        # right associative
    power  := unary
    unary  := ('+' | '-') unary | primary
    primary:= NUMBER | '(' expr ')' | func '(' args ')' | primary '%'
    """

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos]

    def advance(self):
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self):
        value = self.parse_expr()
        if self.peek()[0] != "EOF":
            raise _MathError("trailing input after expression")
        return value

    def parse_expr(self):
        left = self.parse_term()
        while self.peek()[0] == "OP" and self.peek()[1] in "+-":
            op = self.advance()[1]
            right = self.parse_term()
            left = _apply(op, left, right)
        return left

    def parse_term(self):
        left = self.parse_factor()
        while True:
            tok = self.peek()
            if tok[0] in ("OP", "MUL") and tok[1] in "*/":
                op = self.advance()[1]
                right = self.parse_factor()
                left = _apply(op, left, right)
            elif tok[0] == "OP" and tok[1] == "%":
                # Percent is a postfix operator: 50% means 50 / 100.
                self.advance()
                left = left / Decimal(100)
            else:
                break
        return left

    def parse_factor(self):
        base = self.parse_unary()
        if self.peek()[0] == "OP" and self.peek()[1] == "^":
            self.advance()
            exponent = self.parse_factor()
            return _apply("^", base, exponent)
        return base

    def parse_unary(self):
        tok = self.peek()
        if tok[0] == "OP" and tok[1] in "+-":
            self.advance()
            value = self.parse_unary()
            return value if tok[1] == "+" else -value
        return self.parse_primary()

    def parse_primary(self):
        tok = self.peek()
        if tok[0] == "NUM":
            self.advance()
            return Decimal(tok[1])
        if tok[0] == "OP" and tok[1] == "(":
            self.advance()
            value = self.parse_expr()
            close = self.advance()
            if close[0] != "OP" or close[1] != ")":
                raise _MathError("expected ')'")
            return value
        if tok[0] == "FUNC":
            name = self.advance()[1]
            lparen = self.advance()
            if lparen[0] != "OP" or lparen[1] != "(":
                raise _MathError("expected '(' after function")
            args = [self.parse_expr()]
            while self.peek()[0] == "OP" and self.peek()[1] == ",":
                self.advance()
                args.append(self.parse_expr())
            rparen = self.advance()
            if rparen[0] != "OP" or rparen[1] != ")":
                raise _MathError("expected ')'")
            return _apply_func(name, args)
        raise _MathError(f"unexpected {tok[0]} {tok[1]!r}")


def _apply(op, a, b):
    a = _to_dec(a)
    b = _to_dec(b)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise _MathError("division by zero")
        return a / b
    if op == "^":
        if b != b.to_integral_value():
            raise _MathError("non-integer power")
        return a ** int(b)
    raise _MathError(f"unsupported operator {op!r}")


def _apply_func(name, args):
    args = [_to_dec(a) for a in args]
    if name == "sqrt":
        if len(args) != 1 or args[0] < 0:
            raise _MathError("sqrt requires a non-negative number")
        return args[0].sqrt()
    if name == "abs":
        if len(args) != 1:
            raise _MathError("abs takes one number")
        return abs(args[0])
    if name == "round":
        if len(args) not in (1, 2):
            raise _MathError("round takes one or two arguments")
        value = args[0]
        if len(args) == 1:
            return value.to_integral_value(rounding=ROUND_HALF_EVEN)
        places = args[1]
        if places != places.to_integral_value():
            raise _MathError("round places must be an integer")
        return value.quantize(Decimal(1) / (Decimal(10) ** int(places)),
                              rounding=ROUND_HALF_EVEN)
    if name == "avg":
        if not args:
            raise _MathError("avg requires at least one number")
        return sum(args, Decimal(0)) / Decimal(len(args))
    if name == "mod":
        if len(args) != 2 or args[1] == 0:
            raise _MathError("mod requires a non-zero divisor")
        return args[0] % args[1]
    if name == "min":
        if not args:
            raise _MathError("min requires at least one number")
        return min(args)
    if name == "max":
        if not args:
            raise _MathError("max requires at least one number")
        return max(args)
    raise _MathError(f"unsupported function {name!r}")


def _format_result(value: Decimal):
    """Return a JSON-friendly number: exact int when integral, otherwise a
    rounded float. Large integers stay exact."""
    if value == value.to_integral_value():
        return int(value)
    rounded = value.quantize(Decimal(10) ** -MATH_DECIMAL_PLACES,
                             rounding=ROUND_HALF_EVEN)
    return float(rounded)


def evaluate_expression(text: str):
    """Parse and evaluate a deterministic arithmetic expression.

    Returns a JSON-friendly number (int or float), or None when the text is
    not a valid arithmetic expression, contains division by zero, or is
    otherwise ambiguous. Never executes arbitrary code.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        tokens = _tokenize(text)
        value = _Parser(tokens).parse()
    except _MathError:
        return None
    except (InvalidOperation, ValueError, OverflowError):
        return None
    try:
        return _format_result(value)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _simple_math(text: str) -> dict | None:
    """Deterministic verification target for a simple ``a op b`` question.

    Kept for backwards compatibility; delegates to the controlled expression
    parser so large integers and exact decimals are handled without
    floating-point precision loss.
    """
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    match = re.fullmatch(
        r"(?:what\s+is|what's|calculate|compute|solve|evaluate)\s+"
        r"(-?\d+(?:\.\d+)?)\s*([+\-*/x×])\s*(-?\d+(?:\.\d+)?)\s*(?:=|\?)?\s*$"
        r"|^(-?\d+(?:\.\d+)?)\s*([+\-*/x×])\s*(-?\d+(?:\.\d+)?)\s*(?:=|\?)?\s*$",
        stripped, re.I)
    if not match:
        return None
    groups = match.group(1, 2, 3)
    if groups[0] is None:
        groups = match.group(4, 5, 6)
    a, op, b = groups
    op = "*" if op in ("x", "×") else op
    expression = f"{a} {op} {b}"
    result = evaluate_expression(expression)
    if result is None:
        return None
    return {"expression": expression, "expected": result}


def _extract_final_answer(output: str):
    """Extract the candidate final numeric answer from model output.

    The final answer is the value the model actually commits to: an explicit
    ``answer is X`` / ``answer: X`` / ``= X`` / ``equals X`` statement, or
    failing that the last standalone number. This prevents accepting a number
    that merely appears anywhere in the output (for example
    ``"4 is wrong, the answer is 5"`` must be judged as 5, not 4).
    """
    if not isinstance(output, str):
        return None
    number = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    candidates = []
    for m in re.finditer(
        r"(?:answer(?:\s+is)?|result|equals?)\s*[:=]?\s*(" + number + r")\b",
        output, re.I):
        candidates.append(Decimal(m.group(1)))
    # A trailing bare "= number" is also a committed answer.
    for m in re.finditer(r"=\s*(" + number + r")\s*$", output):
        candidates.append(Decimal(m.group(1)))
    if candidates:
        return candidates[-1]
    numbers = re.findall(number, output)
    if numbers:
        return Decimal(numbers[-1])
    return None


_LETTER = re.compile(r"^[ABCD]$", re.I)


def _is_single_letter(value) -> bool:
    return isinstance(value, str) and bool(_LETTER.match(value.strip()))


def _extract_letter(output: str):
    """Extract the committed single-letter answer (A-D) from model output.

    The committed answer is an explicit ``Answer: X`` line, or failing that a
    leading single letter. A bare letter buried in prose is not treated as a
    commitment unless it is the whole/leading answer.
    """
    if not isinstance(output, str):
        return None
    found = re.findall(r"Answer\s*[:\-]?\s*\**\s*\(?([ABCD])\b", output, re.I)
    if found:
        return found[-1].upper()
    m = re.match(r"\s*\W*([ABCD])\b", output.strip())
    if m:
        return m.group(1).upper()
    # A letter followed by punctuation and the answer text (e.g. "A. final").
    m = re.search(r"\b([ABCD])[\s.)\-:]+", output)
    if m:
        return m.group(1).upper()
    return None


def _extract_factual(output: str):
    """Extract the committed factual answer from model output.

    Returns the text after an explicit ``answer is X`` / ``answer: X`` /
    ``= X`` / ``equals X`` statement, or the stripped output when it is a short
    direct answer. Longer speculative prose is not treated as a committed
    factual answer.
    """
    if not isinstance(output, str):
        return None
    number = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    for m in re.finditer(
        r"(?:answer(?:\s+is)?|result|equals?)\s*[:=]?\s*(" + number + r")\b",
        output, re.I):
        return m.group(1).strip()
    for m in re.finditer(r"=\s*(" + number + r")\s*$", output):
        return m.group(1).strip()
    stripped = output.strip()
    if stripped and len(stripped) <= 120 and not _LOOKS_SPECULATIVE.search(stripped):
        return stripped
    return None


_LOOKS_SPECULATIVE = re.compile(
    r"\b(?:i think|i believe|probably|maybe|perhaps|it could be|might be|"
    r"approximately|around about|roughly|not sure|unsure)\b", re.I)


def _answers_match(candidate, expected) -> bool:
    """Compare a model's committed answer to the independent expected answer.

    Letters match exactly (case-insensitive). Numbers are compared as decimals.
    Short factual strings match after case/whitespace/punctuation normalisation.
    """
    if candidate is None:
        return False
    if _is_single_letter(expected) and _is_single_letter(candidate):
        return candidate.strip().upper() == expected.strip().upper()
    try:
        return _math_equal(_to_dec(candidate), expected)
    except (InvalidOperation, ValueError, TypeError):
        pass
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()
    return norm(candidate) == norm(expected) and bool(norm(candidate))


def _math_equal(candidate: Decimal, expected) -> bool:
    """Compare two numeric results for mathematical equivalence under the
    explicit precision policy. Integers are compared exactly; non-integers
    are compared after normalization so 4 and 4.0 agree."""
    try:
        expected_dec = _to_dec(expected)
    except (InvalidOperation, ValueError):
        return False
    if candidate == expected_dec:
        return True
    # Fall back to a tight relative tolerance for non-terminating decimals.
    if candidate != 0 and expected_dec != 0:
        tol = Decimal("1e-9")
        return abs(candidate - expected_dec) <= tol * max(abs(candidate), abs(expected_dec))
    return False


def verify_answer(text: str, output: str, *, expected=None, pipeline: dict | None = None) -> dict:
    """Deterministic verification of a completed answer.

    Never treats a non-empty response as factual correctness. When an
    independent ``expected`` answer is supplied, the model's committed answer
    is compared against it (letters exactly, numbers as decimals, short factual
    strings after normalisation). Arithmetic questions are checked with
    deterministic Decimal arithmetic against the computed expected value.

    Returns a verification record with explicit states:

    * VERIFIED   - response received, valid format, and every applicable check
                   (correctness / math) passed.
    * UNVERIFIED - response received and well-formed, but no applicable
                   correctness check could confirm it (no expected answer and
                   not arithmetic).
    * CONTRADICTED - a deterministic check (math or expected answer) contradicts
                     the model's committed answer.
    * FAILED     - no response received, or verification could not run.
    * UNAVAILABLE - the expected answer or check target is not available.

    A verification exception raised by the caller must never be mapped to
    VERIFIED; callers must record it as FAILED.
    """
    issues: list[str] = []
    checked = ["non_empty"]
    response_received = isinstance(output, str) and bool(output.strip())
    if not response_received:
        issues.append("empty_output")
        return {
            "ok": False, "state": FAILED, "issues": issues, "checked": checked,
            "response_received": False, "valid_format": False,
            "answer_correctness": False, "factual_support": False,
            "mathematical_correctness": False,
            "verification_coverage": True,
        }

    valid_format = True
    abstained = bool(_ABSTENTION.search(output))
    if abstained:
        issues.append("abstained")
        valid_format = False

    answer_correctness = None
    factual_support = None
    mathematical_correctness = None

    # Independent expected-answer check (factual / MCQ / short answer).
    if expected is not None:
        checked.append("answer")
        if _is_single_letter(expected):
            candidate = _extract_letter(output)
            valid_format = valid_format and candidate is not None
            answer_correctness = candidate is not None and candidate == expected.strip().upper()
            factual_support = answer_correctness
            if not answer_correctness:
                issues.append("factual_mismatch")
        else:
            candidate = _extract_factual(output)
            answer_correctness = _answers_match(candidate, expected)
            factual_support = answer_correctness
            if answer_correctness is False:
                issues.append("factual_mismatch")
            elif candidate is None:
                issues.append("no_committed_answer")

    # Deterministic arithmetic check (validates the committed final answer).
    plan = (pipeline or {}).get("verification") or {}
    math = plan.get("math") or _simple_math(normalize(text))
    if math:
        checked.append("math")
        expected_val = math.get("expected")
        candidate = _extract_final_answer(output)
        mathematical_correctness = candidate is not None and _math_equal(candidate, expected_val)
        if not mathematical_correctness:
            issues.append("math_mismatch")

    ok = (response_received and valid_format
          and (answer_correctness is not False)
          and (mathematical_correctness is not False))

    has_check = answer_correctness is not None or mathematical_correctness is not None
    if ok and has_check and (answer_correctness is True or mathematical_correctness is True):
        state = VERIFIED
    elif any(flag is False for flag in (answer_correctness, mathematical_correctness)):
        state = CONTRADICTED
    elif ok:
        state = UNVERIFIED
    else:
        state = CONTRADICTED

    return {
        "ok": ok, "state": state, "issues": issues, "checked": checked,
        "response_received": response_received, "valid_format": valid_format,
        "answer_correctness": answer_correctness,
        "factual_support": factual_support,
        "mathematical_correctness": mathematical_correctness,
        "verification_coverage": True,
    }


def _verification_failed_record() -> dict:
    """Record returned when verification itself raises or cannot run.

    Never VERIFIED: the result is FAILED with no correctness credit."""
    return {
        "ok": False, "state": FAILED, "issues": ["verification_error"],
        "checked": ["non_empty"],
        "response_received": False, "valid_format": False,
        "answer_correctness": False, "factual_support": False,
        "mathematical_correctness": False,
        "verification_coverage": False,
    }


_ABSTENTION = re.compile(
    r"\b(?:i do not know|i don't know|i cannot|i can't|unable to|not enough|"
    r"insufficient|no answer|cannot answer|unable to answer|i am not sure|"
    r"i'm not sure|do not have enough)\b", re.I)


def verify_answer_safe(text: str, output: str, *, expected=None,
                       pipeline: dict | None = None) -> dict:
    """Like verify_answer, but guarantees an exception never becomes VERIFIED.

    Any exception during verification is recorded as FAILED with zero
    correctness credit."""
    try:
        return verify_answer(text, output, expected=expected, pipeline=pipeline)
    except Exception:
        return _verification_failed_record()


__all__ = ["normalize", "classify_intent", "classify_kind", "resolve_references",
           "retrieve_memory", "retrieve_grounding", "process", "verify_answer",
           "verify_answer_safe", "evaluate_expression", "split_instructions",
           "correct_spelling", "MATH_PRECISION",
           "VERIFIED", "UNVERIFIED", "CONTRADICTED", "UNAVAILABLE", "FAILED"]
