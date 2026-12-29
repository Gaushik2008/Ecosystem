"""Bounded, in-session recall for local chat only."""
import re


_STOP = set("the and for with that this what when where which how why can could would should "
            "you your about from have please tell give again earlier remember said was did "
            "just are will does now explain show more".split())


def terms(text):
    return set(re.findall(r"\w{3,}", text.casefold())) - _STOP


def history(turns, question, budget):
    eligible = [t for t in turns if t["mode"] == "chat" and t["state"] == "succeeded"
                and not any(k in t for k in ("memory_ids", "public_command", "planner_query"))]
    if not eligible or budget < 64:
        return []
    query = terms(question)
    if not query or re.search(r"\b(it|that|those|them|same|again)\b", question, re.I):
        query |= terms(eligible[-1]["input"])
    selected = {}

    def take(i, cap):
        nonlocal budget
        t = eligible[i]
        user, reply = t["input"], t["output"]
        room = min(cap, budget) - 64 - len(user)
        if room < min(128, len(reply)):
            return
        if len(reply) > room:
            half = (room - 16) // 2
            reply = reply[:half] + "\n[…omitted…]\n" + reply[-half:]
        budget -= len(user) + len(reply) + 64
        selected[i] = (user, reply)

    # Retain immediate references, then give older topics a share of the window.
    n = len(eligible)
    for i in range(n - 1, max(-1, n - 4), -1):
        take(i, 8000 if i == n - 1 else 4200)
    scores = []
    for i in range(n - 3):
        t = eligible[i]
        score = 3 * len(query & terms(t["input"])) + len(query & terms(t["output"]))
        if score:
            scores.append((score, i))
    for _, i in sorted(scores, reverse=True)[:5]:
        take(i, 3000)
    for i in range(n - 4, max(-1, n - 11), -1):
        if i not in selected:
            take(i, 3000)
    result = []
    for i in sorted(selected):
        user, reply = selected[i]
        result.extend([{"role": "user", "content": user},
                       {"role": "assistant", "content": reply}])
    return result
