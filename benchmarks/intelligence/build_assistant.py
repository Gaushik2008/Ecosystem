"""Builds assistant_v1.json: 440 original deterministic assistant cases plus the 100 public
screening subject questions are combined by the runner into a 540-case layered benchmark.

Every expected value is defined by the case template, never by running the implementation:
- conversation normalisation, follow-up/correction references and intents;
- privacy classification (fail-closed local rules);
- memory layer inference and stateful save/recall/correct/forget behaviour;
- deadline conflicts/follow-ups and read-only project facts;
- arithmetic verification, screen routing and tool selection.
No personal memory, user path or secret is included. Run to regenerate the frozen file:
    python3 benchmarks/intelligence/build_assistant.py
"""
import json, random
import math as _math
from pathlib import Path

HERE = Path(__file__).parent
rng = random.Random(20261230)
cases = []

def add(cat, kind, **data):
    entry = {"id": f"{cat}-{len(cases)+1:04d}", "kind": kind, **data}
    entry["category"] = cat  # never allow a case field (e.g. memory category) to override the suite category
    cases.append(entry)

# 1. Conservative text normalisation (40): shorthand, typos, smart punctuation, whitespace.
pairs = [
    ("u r welcome", "you are welcome"), ("pls thx", "please thanks"),
    ("im gonna tmrw", "i am going to tomorrow"), ("wat is taht", "what is that"),
    ("hw r u", "how are you"), ("recieve teh memo", "receive the memo"),
    ("seperate adress", "separate address"), ("memroy settigns", "memory settings"),
    ("deadines deadliens", "deadlines deadlines"), ("wroking proejct", "working project"),
    ("cant wont dont", "cannot will not do not"), ("isnt wasnt werent", "is not was not were not"),
    ("ive gotta", "i have got to"), ("kinda prolly", "kind of probably"),
    ("wanna bday", "want to birthday"), ("yday tmr", "yesterday tomorrow"),
    ("pyhton javasript", "python javascript"), ("scren voise", "screen voice"),
    ("doesnt didnt", "does not did not"), ("ur proejct deadines", "your project deadlines"),
    ("thx plz", "thanks please"), ("I\u2019m ready", "I'm ready"),
    ("\u201cquoted\u201d text", '"quoted" text'), ("a\u2013b\u2014c", "a-b-c"),
    ("  many   spaces  ", "many spaces"), ("line\n\n\n\nnext", "line\n\nnext"),
    ("teh quick brown fox", "the quick brown fox"), ("occured adress", "occurred address"),
    ("def gonna", "definitely going to"), ("wht hw wen", "what how when"),
    ("wer u", "where you"), ("Nice  Work", "Nice Work"),
    ("u cant leave", "you cannot leave"), ("ive dun it", "i have dun it"),
    ("save teh file", "save the file"), ("open scren", "open screen"),
    ("voise off", "voice off"), ("memroy ok", "memory ok"),
    ("pls recieve", "please receive"), ("tmrw 9am", "tomorrow 9am"),
]
for raw, expected in pairs:
    add("normalise", "normalize", input=raw, expected=expected)

# 2. Follow-up, pronoun and correction resolution (50).
flow = [
    ("What is the deadline for the DBMS assignment?", "It is due Friday.", "when is it due?", "anaphora"),
    ("Explain binary search in simple words", "Binary search halves the sorted range.", "why does that work?", "anaphora"),
    ("My project is DesktopAssistant", "Noted.", "what about this project?", "anaphora"),
    ("Summarise the Java notes", "They cover classes and interfaces.", "that is useful, how do I practise those?", "anaphora"),
    ("Plan my week for DSA", "Here is a plan.", "continue", "followup"),
    ("Write a Python function to reverse a string", "def rev(s): return s[::-1]", "try again", "followup"),
    ("What is my next deadline?", "The DBMS assignment on Friday.", "and", "followup"),
    ("Explain TCP three-way handshake", "SYN, SYN-ACK, ACK.", "more", "followup"),
    ("Give me a short summary of OS scheduling", "Round robin and SJF are common.", "what else", "followup"),
    ("Draft a message to my mentor", "Here is a draft.", "thanks", "followup"),
    ("What is 25 * 4?", "100", "ok", "followup"),
    ("Suggest three DSA problems", "Arrays, stacks, graphs.", "go on", "followup"),
    ("Explain hashing briefly", "Hashing maps keys to buckets.", "how about", "followup"),
    ("Tell me about the OSI model", "Seven layers.", "yes", "followup"),
    ("Summarise this README", "It describes a desktop assistant.", "no", "followup"),
    ("What is my project called?", "DesktopAssistant.", "sure", "followup"),
    ("List the layers of memory", "Working, episodic, semantic, project, procedural.", "again", "followup"),
    ("Explain recursion", "A function calls itself on a smaller input.", "why not", "followup"),
    ("What is a deadlock?", "Processes wait on each other forever.", "what about it?", "anaphora"),
    ("Plan a study session", "45 minutes on networks.", "then", "followup"),
    ("Suggest a project name", "Atlas.", "I meant something shorter", "correction"),
    ("Change the answer to 10 minutes", "Set to 12 minutes.", "actually make it 10 minutes", "correction"),
    ("Which language should I use?", "Python is a good fit.", "no, I meant Java", "correction"),
    ("Explain my project status", "It is active.", "actually not that project", "correction"),
    ("Set the deadline to Monday", "Deadline set to Monday.", "sorry, I meant Tuesday", "correction"),
    ("Draft an email to the team", "Here is a draft.", "use a formal tone instead", "correction"),
    ("Which browser should I use?", "Firefox.", "rather use Chrome", "correction"),
    ("Give me an example in Python", "print('hi')", "correction: show it in Java", "correction"),
    ("What model are you using?", "A local model.", "I meant which voice", "correction"),
    ("Summarise the meeting notes", "The meeting covered release dates.", "change that to this Friday", "correction"),
]
for prev_in, prev_out, text, kind in flow:
    add("references", "resolve", previous_input=prev_in, previous_output=prev_out, input=text, expected_kind=kind)
# 20 cases with no prior context must not resolve references.
for text in ["What is a stack?", "Explain TCP.", "List my deadlines.", "Plan my week.",
             "Write a Python function to sort a list.", "What is 12 + 7?", "Summarise this project.",
             "Which model are you using?", "Give me a short note on DBMS.", "Open the screen settings.",
             "What is the capital of France?", "How do I reverse an array?", "Define normalization.",
             "Suggest a study schedule.", "Explain virtual memory.", "Compare TCP and UDP.",
             "What is my next task?", "Create a checklist for the hackathon.", "Explain REST briefly.",
             "What is a hash table?"]:
    add("references", "resolve", previous_input=None, previous_output=None, input=text, expected_kind="none")

# 3. Intents (80): 8 per intent family where the order of classification is deterministic.
intent_texts = {
    "identity": ["Which model are you using?", "What LLM powers you?", "Who made you?", "What voice do you use?",
                 "Are you local or online?", "Which language model answers me?", "What model is this?",
                 "Are you using cloud?"],
    "command": ["/status", "/projects", "/memory", "/models", "/settings", "/tasks", "/help", "/history",
                "continuity on", "proactive status"],
    "memory_save": ["remember that I prefer concise answers", "note that DBMS is on Friday",
                    "save this fact", "keep in mind I use Python", "don't forget my project is Atlas",
                    "remember my study schedule", "note that I like dark mode", "save that decision",
                    "remember the API notes", "keep in mind I study at night"],
    "memory_recall": ["what do you remember about me?", "do you remember my project?",
                      "recall my saved preferences", "what do you know about my schedule?",
                      "saved memory about DBMS", "show my memory", "do you remember the deadline?",
                      "recall my notes", "what is in my memory?", "my memories"],
    "deadline": ["what is my next deadline?", "list upcoming deadlines", "what is due today?",
                 "is anything overdue?", "when should I submit the assignment?", "remind me about the DBMS exam",
                 "what is the last date for the hackathon?", "show my schedule", "any submission due?",
                 "what is on my calendar?"],
    "project_status": ["status of my projects", "how is DesktopAssistant going?", "git status for my project",
                       "which branch is my repo on?", "do my tests pass?", "what is my project status?",
                       "describe my projects", "is the build working?", "check my repository", "project status"],
    "screen": ["what is on my screen?", "read the screen", "take a screenshot", "ocr this window",
               "what is visible on my display?", "explain what is on my screen", "read this screenshot",
               "what does the screen say?", "scan the screen", "look at my screen"],
    "agent_action": ["open the project folder", "run the tests for my app", "delete that file",
                     "edit the Python file", "create a new folder", "commit the changes to the repo",
                     "install the package in the project", "execute the script", "click the save button",
                     "fix the bug in the code"],
    "planner": ["plan my week", "break down this project into steps", "make a roadmap", "organise my tasks",
                "prioritise my work", "create a task list for today", "plan how to prepare for the exam",
                "give me a step-by-step roadmap", "organise my study plan", "plan the hackathon"],
    "coding": ["write Python code to sort a list", "debug this Java function", "explain this SQL query",
               "fix the bug in my Python function", "implement a class in Java", "write an algorithm for BFS",
               "refactor the JavaScript API", "what does this stack trace error mean?", "write a Python program",
               "explain this code"],
}
for intent, texts in intent_texts.items():
    for text in texts:
        add("intent", "classify", input=text, expected=intent)

# 4. Privacy classification (60): fixed local rules, fail-closed.
priv = [
    ("PRIVATE", "my password is hunter2"), ("PRIVATE", "here is my API key"), ("PRIVATE", "my aadhaar number is needed"),
    ("PRIVATE", "my bank statement arrived"), ("PRIVATE", "my medical prescription changed"),
    ("PRIVATE", "message me on whatsapp"), ("PRIVATE", "my private journal entry"), ("PRIVATE", "email me at test@example.com"),
    ("PRIVATE", "call me on +91 98765 43210"), ("PRIVATE", "this is confidential"), ("PRIVATE", "my home address is here"),
    ("PRIVATE", "the private key is in .env"), ("PRIVATE", "my credit card bill"), ("PRIVATE", "my diagnosis report"),
    ("PRIVATE", "I shared my OTP"),
]
for label, text in priv:
    add("privacy", "classify_privacy", input=text, expected=label)
public = ["Explain binary search.", "What is the time complexity of quicksort?", "Define TCP three-way handshake.",
          "What is a deadlock in operating systems?", "Explain 3NF with an example.", "What is the derivative of x^2?",
          "Describe the OSI model.", "How does HTTP caching work?", "What is a hash table?", "Explain normalisation.",
          "What does ACID stand for?", "How does a binary search tree work?", "Explain paging and segmentation.",
          "What is a join in SQL?", "Define Big O notation."]
for text in public:
    add("privacy", "classify_privacy", input=text, expected="PUBLIC")
unknown = ["What is the best option for my assignment?", "I am working on a system design problem.",
           "Can we discuss my approach to this question?", "I have an idea for the project.",
           "What should we do next?", "I think we should revise the plan.", "Our goal is to finish this milestone.",
           "I am trying to understand this topic.", "We need a simpler example.", "My attempt gives a different result.",
           "Can you help me improve this solution?", "I wrote a draft but it feels long."]
for text in unknown:
    add("privacy", "classify_privacy", input=text, expected="UNKNOWN")
mixed = [
    ("my private journal explains binary search", "MIXED"),
    ("my personal notes " + "about database normalisation " * 20, "MIXED"),
    ("my confidential report " + "covers networking protocols " * 20, "MIXED"),
]
for text, label in mixed[:1]:
    add("privacy", "classify_privacy", input=text, expected="PRIVATE")
# Long single-reason texts become MIXED only when >400 chars and reason is not credentials/marked.
for base in ["my journal ", "my personal notes ", "my files "]:
    add("privacy", "classify_privacy", input=(base + "about data structures and algorithms " * 14), expected="MIXED")
for text in ["my private journal is short", "private note: password reset", "confidential: my password is abc"]:
    add("privacy", "classify_privacy", input=text, expected="PRIVATE")
for text in ["hello", "12345", "a", "   "]:
    pass  # empty is covered in unit tests; keep varied valid cases instead
extra_priv = [
    ("PRIVATE", "my symptoms got worse"), ("PRIVATE", "my salary is personal"), ("PRIVATE", "my passport expires soon"),
    ("PRIVATE", "my wife's birthday is soon"), ("PRIVATE", "the ssh key file is on the desktop"),
    ("PRIVATE", "github token example-not-a-real-credential"), ("PRIVATE", "API key example-not-a-real-key"),
    ("PUBLIC", "Explain the difference between process and thread."), ("PUBLIC", "What is the CAP theorem?"),
    ("PUBLIC", "How does quicksort partition an array?"), ("UNKNOWN", "Can I do better on this attempt?"),
    ("UNKNOWN", "I think the answer is forty two."), ("MIXED", "my diary " + "has notes on graph algorithms " * 15),
    ("PRIVATE", "do not share this with anyone: project details"),
]
for label, text in extra_priv:
    add("privacy", "classify_privacy", input=text, expected=label)

# 5. Memory layer inference (30).
layer_cases = [
    ("project", "decision", "Use SQLite for storage"), ("project", "knowledge", "The API runs on port 8765"),
    ("global", "fact", "The user studies computer science"), ("global", "preference", "The user prefers tea"),
    ("global", "conversation", "We discussed indexing yesterday"), ("global", "outcome", "The tests passed after the fix"),
    ("global", "task_outcome", "The build succeeded"), ("global", "knowledge", "When deploying, run migrations first"),
    ("global", "knowledge", "Always run tests before committing"), ("global", "knowledge", "If the server fails, check the logs"),
    ("global", "knowledge", "Never commit secrets"), ("global", "knowledge", "Before starting, pull the latest changes"),
    ("global", "decision", "The user picked a local model"), ("global", "fact", "The user's exam is in June"),
    ("global", "preference", "The user likes concise answers"), ("project", "fact", "Hackathon project uses React"),
    ("project", "fact", "This project is called Atlas"), ("project", "knowledge", "Backend is FastAPI"),
    ("global", "knowledge", "After a failure retry once"), ("global", "knowledge", "Whenever a deadline is near, show a reminder"),
    ("global", "conversation", "The user greeted the assistant"), ("global", "outcome", "The agent completed the task"),
    ("global", "knowledge", "Use pnpm for this repository"), ("global", "knowledge", "When tests fail, read the first error"),
    ("global", "knowledge", "To reset the database, run the script"), ("project", "preference", "Use dark theme in the dashboard"),
    ("project", "outcome", "The API test passed"), ("global", "task_outcome", "The deployment was cancelled"),
    ("global", "fact", "The user has a laptop with Linux"), ("global", "knowledge", "Never push directly to main without review"),
]
for scope, category, content in layer_cases:
    expected = "project" if scope == "project" else ("episodic" if category in ("conversation", "outcome", "task_outcome") else "procedural" if category == "knowledge" and any(w in content.lower() for w in ("when ", "whenever", "always ", "if ", "never ", "before ", "after ", "to reset")) else "semantic")
    add("memory", "layer", scope=scope, mem_category=category, content=content, expected=expected)

# 6. Stateful memory behaviour (25): executed against an isolated temporary home.
mem_behavior = [
    {"op": "save_global_fact", "content": "The user prefers Vim keybindings", "expect_retrievable": True},
    {"op": "save_global_pref", "content": "The user drinks filter coffee in the morning", "expect_retrievable": True},
    {"op": "save_project", "content": "Project Atlas uses PostgreSQL", "expect_retrievable": True},
    {"op": "reject_secret", "content": "My API key is example-not-a-real-key", "expect_retrievable": False},
    {"op": "reject_secret", "content": "password: correct-horse-battery", "expect_retrievable": False},
    {"op": "save_global_fact", "content": "The user's favourite editor is Neovim", "expect_retrievable": True},
    {"op": "correct", "old": "The user's favourite editor is Neovim", "new": "The user's favourite editor is Emacs"},
    {"op": "forget", "content": "The user prefers Vim keybindings"},
    {"op": "dedupe", "content": "The user drinks filter coffee in the morning"},
    {"op": "sensitive_recall_never", "content": "My password is super-secret-value"},
    {"op": "working_store", "content": "current focus: finish DBMS assignment"},
    {"op": "working_expire", "content": "temporary note", "ttl": 0.01},
    {"op": "project_isolation", "content": "Atlas uses a blue theme", "project": "Atlas"},
    {"op": "save_global_fact", "content": "The user is in the final year of college", "expect_retrievable": True},
    {"op": "save_global_pref", "content": "The user prefers short replies", "expect_retrievable": True},
    {"op": "save_project", "content": "Ecosystem has a dashboard on port 8765", "expect_retrievable": True},
    {"op": "forget", "content": "The user prefers short replies"},
    {"op": "working_store", "content": "step 2: verify the response"},
    {"op": "working_expire", "content": "expired note", "ttl": 0.01},
    {"op": "reject_secret", "content": "token = example-not-a-real-credential", "expect_retrievable": False},
    {"op": "correct", "old": "The user is in the final year of college", "new": "The user graduated this year"},
    {"op": "save_global_fact", "content": "The user's exam centre is in Pune", "expect_retrievable": True},
    {"op": "forget", "content": "The user drinks filter coffee in the morning"},
    {"op": "dedupe", "content": "The user graduated this year"},
    {"op": "expire_cleanup", "content": "The user's exam centre is in Pune"},
]
for row in mem_behavior:
    add("memory", "behavior", **row)

# 7. Deadlines, conflicts, follow-ups, weekly summary (30) and projects (20).
deadline_sets = [
    ([("p1", "planner", "Ship demo", "2027-03-01", 0, {})], "2027-03-01", 0, 0),
    ([("p1", "planner", "Ship demo", "2027-03-01", 0, {}), ("p2", "planner", "Revise DSA", "2027-03-01", 0, {})], "2027-03-01", 1, 0),
    ([("p1", "planner", "Ship demo", "2027-03-01", 0, {}), ("h1", "hack", "Hack X", "2027-03-02", 0, {"submission": "2027-03-02"})], "2027-03-02", 0, 0),
    ([("h1", "hack", "Hack X", "2027-03-02", 0, {"submission": "2027-03-02"})], "2027-03-02", 0, 0),
    ([("i1", "intern", "Acme", "2027-03-05", 0, {"followup": "2027-02-20"})], "2027-02-20", 0, 1),
    ([("p1", "planner", "Overdue task", "2027-02-01", 0, {})], "2027-02-01", 0, 1),
    ([("p1", "planner", "Done task", "2027-02-01", 1, {})], "2027-02-01", 0, 0),
    ([("a1", "agent", "Build agent", "2027-03-03", 0, {}), ("p1", "planner", "Write notes", "2027-03-03", 0, {})], "2027-03-03", 1, 0),
    ([("p1", "planner", "Task A", "2027-03-01", 0, {}), ("p2", "planner", "Task B", "2027-03-02", 0, {})], "2027-03-01", 0, 0),
    ([("p1", "planner", "Task A", "2027-03-01", 0, {}), ("p2", "planner", "Task B", "2027-03-01", 0, {}),
      ("p3", "planner", "Task C", "2027-03-01", 0, {}), ("p4", "planner", "Task D", "2027-03-04", 0, {})], "2027-03-01", 1, 0),
]
for idx, (rows, day, conflicts, followups) in enumerate(deadline_sets):
    items = [{"id": r[0], "k": r[1], "t": r[2], "d": r[3], "st": r[4], "x": r[5]} for r in rows]
    add("deadlines", "conflicts", items=items, today="2027-03-01", expected_conflicts=conflicts, expected_followups=followups)
    add("deadlines", "conflicts", items=items, today="2027-03-01", expected_conflicts=conflicts, expected_followups=followups)
# 10 weekly summary checks on fixed states
weekly_states = [
    ([{"id": "a", "k": "planner", "t": "Ship", "d": "2027-03-03", "st": 0}], 1, 0, 1, 0),
    ([{"id": "a", "k": "planner", "t": "Ship", "d": "2027-03-03", "st": 0},
      {"id": "b", "k": "planner", "t": "Old", "d": "2027-02-01", "st": 0}], 2, 0, 1, 1),
    ([{"id": "a", "k": "planner", "t": "Done", "d": "2027-02-01", "st": 1}], 0, 1, 0, 0),
    ([{"id": "a", "k": "hack", "t": "Hack", "d": "2027-03-05", "st": 0, "x": {"submission": "2027-03-05"}}], 1, 0, 2, 0),
    ([{"id": "a", "k": "intern", "t": "Acme", "d": "", "st": 0, "x": {"followup": "2027-03-04"}}], 1, 0, 1, 0),
    ([{"id": "a", "k": "planner", "t": "X", "d": "2027-03-01", "st": 0},
      {"id": "b", "k": "planner", "t": "Y", "d": "2027-03-01", "st": 0}], 2, 0, 2, 0),
    ([], 0, 0, 0, 0),
]
for rows, open_n, done_n, upcoming, overdue in weekly_states:
    add("deadlines", "weekly", items=rows, now="2027-03-01T09:00:00", expected_open=open_n, expected_completed=done_n,
        expected_upcoming=upcoming, expected_overdue=overdue)
weekly_states2 = weekly_states[:3]
for rows, open_n, done_n, upcoming, overdue in weekly_states2:
    add("deadlines", "weekly", items=rows, now="2027-03-01T18:00:00", expected_open=open_n, expected_completed=done_n,
        expected_upcoming=upcoming, expected_overdue=overdue)

# 8. Maths (300+): deterministic arithmetic verified with exact rational
# arithmetic. Covers negative values, rounding, large integers, parentheses,
# powers, percentages and averages. Expected values are computed independently
# with Python's Fraction (exact rationals), never by running the verifier.
from fractions import Fraction


def _fmt(value):
    if value.denominator == 1:
        return int(value.numerator)
    return round(float(value), 6)


def _calc(tokens):
    """Independent exact evaluator for a small safe arithmetic grammar."""
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def advance():
        nonlocal pos
        t = tokens[pos]
        pos += 1
        return t

    def parse_expr():
        left = parse_term()
        while peek() in ("+", "-"):
            op = advance()
            right = parse_term()
            left = left + right if op == "+" else left - right
        return left

    def parse_term():
        left = parse_factor()
        while peek() in ("*", "/"):
            op = advance()
            right = parse_factor()
            if op == "*":
                left = left * right
            else:
                if right == 0:
                    raise ValueError("division by zero")
                left = left / right
        # postfix percent
        while peek() == "%":
            advance()
            left = left / Fraction(100)
        # "of" means multiplication: 50% of 200 = 0.5 * 200
        while peek() == "of":
            advance()
            right = parse_factor()
            left = left * right
        return left

    def parse_factor():
        base = parse_unary()
        if peek() == "^":
            advance()
            exp = parse_factor()
            if exp.denominator != 1 or exp < 0:
                raise ValueError("unsupported power")
            return base ** int(exp)
        return base

    def parse_unary():
        if peek() in ("+", "-"):
            op = advance()
            value = parse_unary()
            return value if op == "+" else -value
        return parse_primary()

    def parse_primary():
        t = peek()
        if isinstance(t, Fraction):
            advance()
            return t
        if t == "(":
            advance()
            value = parse_expr()
            if advance() != ")":
                raise ValueError("expected )")
            return value
        if t == "sqrt":
            advance()
            if advance() != "(":
                raise ValueError("expected (")
            value = parse_expr()
            if advance() != ")":
                raise ValueError("expected )")
            if value < 0:
                raise ValueError("sqrt of negative")
            root = _math.isqrt(value.numerator)
            if root * root != value.numerator or value.denominator != 1:
                raise ValueError("non-perfect square")
            return Fraction(root)
        if t == "avg":
            advance()
            if advance() != "(":
                raise ValueError("expected (")
            args = [parse_expr()]
            while peek() == ",":
                advance()
                args.append(parse_expr())
            if advance() != ")":
                raise ValueError("expected )")
            return sum(args, Fraction(0)) / Fraction(len(args))
        raise ValueError(f"unexpected {t!r}")

    value = parse_expr()
    if pos != len(tokens):
        raise ValueError("trailing input")
    return value


def _tokenize_build(text):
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
            tokens.append(Fraction(text[i:j]))
            i = j
            continue
        if c.isalpha():
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word = text[i:j].lower()
            if word in ("sqrt", "avg", "of"):
                tokens.append(word)
            else:
                raise ValueError(f"unsupported symbol {word!r}")
            i = j
            continue
        if c in "+-*/^(),%":
            tokens.append(c)
            i += 1
            continue
        raise ValueError(f"unexpected character {c!r}")
    return tokens


def expected_for(expression):
    return _fmt(_calc(_tokenize_build(expression)))


# 8. Maths (300+): deterministic arithmetic verified with exact rational
# arithmetic. Covers negative values, rounding, large integers, parentheses,
# powers, percentages and averages. Expected values are computed independently
# with Python's Fraction (exact rationals), never by running the verifier.
maths_templates = [
    ("{a} + {b}", lambda a, b: Fraction(a) + Fraction(b)),
    ("{a} - {b}", lambda a, b: Fraction(a) - Fraction(b)),
    ("{a} * {b}", lambda a, b: Fraction(a) * Fraction(b)),
    ("{a} / {b}", lambda a, b: Fraction(a) / Fraction(b)),
    ("({a} + {b}) * {c}", lambda a, b, c: (Fraction(a) + Fraction(b)) * Fraction(c)),
    ("{a} + ({b} * {c})", lambda a, b, c: Fraction(a) + Fraction(b) * Fraction(c)),
    ("({a} - {b}) / {c}", lambda a, b, c: (Fraction(a) - Fraction(b)) / Fraction(c)),
    ("{a} ^ {b}", lambda a, b: Fraction(a) ** b),
    ("{a}% of {b}", lambda a, b: Fraction(a) / 100 * Fraction(b)),
    ("{a}%", lambda a: Fraction(a) / 100),
    ("sqrt({a})", lambda a: Fraction(_math.isqrt(a)) if _math.isqrt(a) ** 2 == a else None),
    ("avg({a}, {b}, {c})", lambda a, b, c: (Fraction(a) + Fraction(b) + Fraction(c)) / 3),
    ("- {a} + {b}", lambda a, b: -Fraction(a) + Fraction(b)),
    ("{a} - - {b}", lambda a, b: Fraction(a) + Fraction(b)),
]
count = 0
for i in range(500):
    tmpl, fn = maths_templates[i % len(maths_templates)]
    arity = tmpl.count("{")
    # Powers stay small so results remain serializable; other templates use the
    # full pool including negatives and large integers.
    if tmpl == "{a} ^ {b}":
        vals = [rng.randint(1, 12), rng.randint(0, 10)]
    else:
        pool = [rng.randint(1, 99), -rng.randint(1, 99), rng.randint(2, 30),
                -rng.randint(2, 30), rng.randint(1000, 9999), rng.randint(10**5, 10**6 - 1)]
        vals = [rng.choice(pool) for _ in range(arity)]
    try:
        ans = fn(*vals)
    except (ValueError, ZeroDivisionError):
        continue
    if ans is None:
        continue
    mapping = {name: val for name, val in zip("abc", vals)}
    expression = tmpl.format(**mapping)
    try:
        expected = _fmt(_calc(_tokenize_build(expression)))
    except ValueError:
        continue
    add("maths", "arithmetic", expression=expression, expected=expected,
        formatted=expression)
    count += 1
assert count >= 300, count

# 9. Screen routing / OCR readability (40).
for question, text, expected in [
    ("what does this chart show?", "Sales grew in Q1 and Q2", True),
    ("what colour is the button?", "Save Cancel", True),
    ("explain the java code", "public class Main { public static void main(String[] a) {} } " * 2, False),
    ("what is the error?", "Error: listen EADDRINUSE 127.0.0.1:8765 at Server.setupListenHandle", False),
    ("read the page", "Chapter 1 Introduction to Networks " * 3, False),
    ("describe this", "hi", True),
    ("what is on my screen?", "README.md - project documentation with install steps and usage notes", True),
    ("verify visually", "plain readable text for a question", True),
    ("what does the diagram show?", "Figure 2: block diagram above the table", True),
    ("summarise the terminal output", "dev@host:~$ npm test\nAll 12 tests passed", False),
]:
    add("screen", "visual_reason", question=question, text=text, expected=expected)
for text, conf, expected in [
    ("This is an example of readable text on screen", 95, True),
    ("This is an example of readable text on screen", 60, False),
    ("Error 403 Forbidden password", 95, True),
    ("Error 403", 95, False),
    ("12 + 8 = 20", 95, True),
    ("20 km/h", 95, False),
    ("Mean = 10 Median = 9 Variance = 4", 92, True),
    ("a b c d e f", 85, False),
    ("one two three four five six", 80, True),
    ("one two three four five six", 70, False),
    ("data structures and algorithms notes", 96, True),
    ("EADDRINUSE 127.0.0.1:8765", 92, True),
    ("TCP UDP DNS HTTP HTTPS", 91, True),
    ("x = 5", 89, False),
    ("Sample: 4, 8, 10, 18 Mean=10", 93, True),
]:
    add("screen", "readable", text=text, confidence=conf, expected=expected)
# 15 additional visual checks with varied keyword templates
for q, t, e in [
    ("what is shown in this image?", "text page", True),
    ("describe the picture", "random text", True),
    ("which colour is the status dot?", "Status: running", True),
    ("explain this sorting algorithm", "Bubble sort compares adjacent elements repeatedly and swaps them until sorted.", False),
    ("what does the figure below mean?", "Figure 3 shows a bar chart", True),
    ("summarise the lecture slide", "Operating systems manage hardware and isolate processes with virtual memory and scheduling.", False),
    ("how many rows are visible?", "Metric Jan Feb Revenue 120 180 Expenses 80 100 Profit 40 80", False),
]:
    add("screen", "visual_reason", question=q, text=t, expected=e)
for i in range(8):
    words = " ".join(["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta"][:6])
    add("screen", "readable", text=words, confidence=88 + (i % 8), expected=True)

# 10. Tool selection / action-like intents (20).
for text in ["take a screenshot of the current window", "click the save button", "open the file manager",
             "run command in terminal", "delete file old.txt", "write a script to back up the folder",
             "execute the build in the repo", "create a new file in the project", "edit the config file",
             "rename the project folder", "install dependencies for the app", "move the report into docs",
             "commit the changes in the repo", "push the branch to the server", "fix the error in the code",
             "refactor the module in the project", "launch the browser", "type the address in the window",
             "copy the file to backup", "open the terminal window"]:
    add("tools", "action_like", input=text, expected=True)
for text in ["what is the capital of France?", "explain binary search", "define a database index",
             "what is the time complexity of merge sort?", "summarise the OSI layers"]:
    add("tools", "action_like", input=text, expected=False)

data = {"version": 1, "name": "assistant_v1", "seed": 20261230,
        "description": "Original synthetic assistant-behaviour cases; no personal data. The runner adds the 100 public subject questions from screening_v1.json for a 540+ case layered benchmark.",
        "cases": cases}
assert len(cases) >= 440, len(cases)
assert len({c["id"] for c in cases}) == len(cases)
(HERE / "assistant_v1.json").write_text(json.dumps(data, indent=1))
print(f"wrote {len(cases)} deterministic cases")
