"""Task analysis, platform scoring and recommendation rendering."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from jarvis_hub import feedback
from jarvis_hub.providers import PROVIDERS
from jarvis_hub.profiles import (
    PlatformProfile,
    load_profiles,
)

# Keyword -> (dimension, weight). A task's "needs" are the max weight per dimension.
_RULES: List[tuple[str, str, float]] = [
    (r"\b(code(?! editor)|bugs?|fix|implement|function|class|script|compile|build|tests?|api|endpoint|lint|debug|stack trace|exception|pull request|merge conflict|code review)\b", "coding", 1.0),
    (r"\b(refactor|rename|migrate|migration|across (the )?(repo|codebase|files)|multi-?file|whole (repo|codebase)|restructure|upgrade (the )?(deps|dependencies))\b", "refactor", 1.0),
    (r"\b(create|write|develop|make|design)\b.{0,55}\b(app|application|software|website|extension|package|plugin|component|library)\b", "coding", 1.0),
    (r"\b(say|speak|voice|hands-?free|read (it )?aloud|dictate|listen|wake word)\b", "voice", 1.0),
    (r"\b(research|compare|summari[sz]e|find out|look up|investigate|sources?|literature|market|competitors?|pros and cons|news)\b", "research", 1.0),
    (r"\b(every (day|morning|night|week)|daily|weekly|schedule|recurring|overnight|in the background|monitor|watch for|long[- ]running)\b", "long_running", 1.0),
    (r"\b(quick|what is|what's|how do i|explain|define|remind|convert|calculate)\b", "quick_chat", 0.8),
    (r"\b(memory|remember|my notes|knowledge base|my files|calendar|email|inbox)\b", "tool_use", 0.8),
]

# An app name alone is a weak signal. Use action verbs to distinguish requests
# to control an app from writing software or asking about it.
_DESKTOP_ACTION = re.compile(
    r"\b(open(?![- ]source\b)|launch|start|close|switch to|click|type into|play|pause|"
    r"(?:set|adjust|raise|lower|turn up|turn down) (?:the )?volume|(?:take|capture) (?:a )?screenshot)\b",
    re.IGNORECASE,
)
_DESKTOP_SUBJECT = re.compile(
    r"\b(volume|screenshot|window|tab|app|browser|desktop|spotify|youtube|timer|alarm)\b", re.IGNORECASE
)
_EXPLANATION = re.compile(r"^\s*(how (do|can|would) i|how to|what is|what's|explain)\b", re.IGNORECASE)
_PRIVATE_RE = re.compile(
    r"\b(private|confidential|secrets?|proprietary|nda|internal[- ]only|do not share|"
    r"api[-_ ]?keys?|passwords?|credentials?|tokens?|medical|patients?|client[- ]data|"
    r"personal[- ]data|offline|local[- ]only)\b|(?<!\w)\.env\b",
    re.IGNORECASE,
)
_FREE_RE = re.compile(r"\b(free|no cost|cheap|budget|without paying)\b", re.IGNORECASE)

# Penalty applied to hosted platforms when the task looks sensitive.
_PRIVATE_CAP_THRESHOLD = 0.5


@dataclass
class TaskAnalysis:
    needs: Dict[str, float]
    sensitive: bool
    matched: List[str] = field(default_factory=list)
    source: str = "keywords"          # "keywords", "keywords (fallback: why)" or "llm (model)"


@dataclass
class PlatformScore:
    profile: PlatformProfile
    score: float
    available: Optional[bool]          # True / False / None (unknown)
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class Recommendation:
    task: str
    analysis: TaskAnalysis
    ranked: List[PlatformScore]

    @property
    def best(self) -> PlatformScore:
        return self.ranked[0]

    def render(self, top_n: int = 3, *, show_recommendation: bool = True) -> str:
        a = self.analysis
        needs = ", ".join(f"{k} ({v:.1f})" for k, v in sorted(a.needs.items(), key=lambda kv: -kv[1])) or "general"
        lines = [
            "## Task analysis",
            f"- Read by: {a.source}",
            f"- Needs: {needs}",
            f"- Sensitive data: {'yes - local platforms strongly preferred' if a.sensitive else 'no signal detected'}",
            "",
            "## Ranking",
            "| # | Platform | Fit | Ready? |",
            "|---|----------|-----|--------|",
        ]
        for i, s in enumerate(self.ranked, 1):
            ready = {True: "yes", False: "not detected", None: "unknown"}[s.available]
            lines.append(f"| {i} | {s.profile.name} | {s.score:.0f}/100 | {ready} |")
        lines.append("")
        for i, s in enumerate(self.ranked[:top_n], 1):
            p = s.profile
            lines.append(f"### {i}. {p.name}")
            lines.append(p.summary)
            if s.reasons:
                lines.append("**Why it fits:** " + "; ".join(s.reasons))
            lines.append("**Pros**")
            lines += [f"- {x}" for x in p.pros]
            lines.append("**Cons**")
            lines += [f"- {x}" for x in p.cons]
            if s.warnings:
                lines.append("**Watch out for this task**")
                lines += [f"- {x}" for x in s.warnings]
            if s.available is False:
                lines.append(f"**Setup needed:** {p.setup_hint}")
            lines.append("")
        if show_recommendation:
            lines.append(
                f"**Recommendation:** {self.best.profile.name}. "
                "Scores come from editable heuristics in `src/jarvis_hub/profiles.py`, so treat them as a starting point."
            )
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "task": self.task,
            "needs": self.analysis.needs,
            "sensitive": self.analysis.sensitive,
            "analysis_source": self.analysis.source,
            "best": self.best.profile.id,
            "ranking": [
                {"id": s.profile.id, "name": s.profile.name, "score": s.score,
                 "available": s.available, "reasons": s.reasons, "warnings": s.warnings}
                for s in self.ranked
            ],
        }


def analyze_task(task: str) -> TaskAnalysis:
    needs: Dict[str, float] = {}
    # "VS Code" is a product name, even in a mixed request such as
    # "open VS Code and fix a bug". Preserve any other coding signals.
    text = re.sub(r"\b(?:vs|visual studio) code\b", "editor", task, flags=re.IGNORECASE)
    for pattern, dim, weight in _RULES:
        if re.search(pattern, text, re.IGNORECASE):
            if weight > needs.get(dim, 0.0):
                needs[dim] = weight
    if not _EXPLANATION.search(text) and (
        _DESKTOP_ACTION.search(text) or (not needs and _DESKTOP_SUBJECT.search(text))
    ):
        needs["desktop"] = 0.8
    matched = sorted(needs)
    sensitive = bool(_PRIVATE_RE.search(task))
    if sensitive:
        needs["private"] = 1.0
    if _FREE_RE.search(task):
        needs["free"] = 1.0
    # Nothing matched: treat as a quick general request.
    if not needs:
        needs["quick_chat"] = 0.6
    # A refactor is also a coding task.
    if "refactor" in needs:
        needs["coding"] = max(needs.get("coding", 0.0), 0.8)
    return TaskAnalysis(needs=needs, sensitive=sensitive, matched=matched)


def analyze(task: str, use_llm: Optional[bool] = None) -> TaskAnalysis:
    """Keyword analysis, upgraded by the optional LLM classifier when configured.

    use_llm: None = use it if JARVIS_HUB_LLM_URL is set; True = require it (falls back with the
    reason shown); False = never.
    """
    kw = analyze_task(task)
    if use_llm is False:
        return kw
    from jarvis_hub import classifier
    try:
        cfg = classifier.config_from_env()
        if cfg is None:
            if use_llm:
                kw.source = "keywords (fallback: JARVIS_HUB_LLM_URL is not set)"
            return kw
        if kw.sensitive and os.environ.get("JARVIS_HUB_LLM_ALLOW_SENSITIVE") != "1":
            kw.source = "keywords (sensitive task, classifier skipped)"
            return kw
        res = classifier.classify(task, cfg)
    except classifier.ClassifierError as exc:
        kw.source = f"keywords (fallback: {exc})"
        return kw
    needs = dict(res["needs"])
    sensitive = res["sensitive"] or kw.sensitive          # the model can raise, never lower
    if sensitive:
        needs["private"] = 1.0
    if res["wants_free"] or "free" in kw.needs:
        needs["free"] = 1.0
    if "refactor" in needs:
        needs["coding"] = max(needs.get("coding", 0.0), 0.8)
    return TaskAnalysis(needs=needs, sensitive=sensitive, matched=sorted(res["needs"]),
                        source=f"llm ({res['model']})")


# ---- availability probes ---------------------------------------------------

def _which(name: str) -> bool:
    return shutil.which(name) is not None


def default_probes() -> Dict[str, Callable[[], Optional[bool]]]:
    return {pid: (lambda p=provider: p.available(_which, interactive=True))
            for pid, provider in PROVIDERS.items()}


# ---- scoring ----------------------------------------------------------------

def score_platform(
    profile: PlatformProfile, analysis: TaskAnalysis, available: Optional[bool]
) -> PlatformScore:
    total_need = sum(analysis.needs.values()) or 1.0
    raw = sum(w * profile.caps.get(dim, 0.0) for dim, w in analysis.needs.items())
    score = 100.0 * raw / total_need
    reasons: List[str] = []
    warnings: List[str] = []

    for dim, w in sorted(analysis.needs.items(), key=lambda kv: -kv[1]):
        cap = profile.caps.get(dim, 0.0)
        if cap >= 0.8:
            reasons.append(f"strong at {dim.replace('_', ' ')}")
    for dim, w in analysis.needs.items():
        if w >= 0.8 and profile.caps.get(dim, 0.0) <= 0.2 and dim not in ("private", "free"):
            warnings.append(f"weak at {dim.replace('_', ' ')}, which this task needs")
            score *= 0.6

    if analysis.sensitive and profile.caps.get("private", 0.0) < _PRIVATE_CAP_THRESHOLD:
        warnings.append("task looks sensitive but this platform sends data to a hosted provider")
        score *= 0.5
    if available is False:
        warnings.append("not detected on this machine right now")
        score *= 0.7
    return PlatformScore(profile, round(max(score, 0.0), 1), available, reasons, warnings)


def recommend(
    task: str,
    *,
    profiles: Optional[Dict[str, PlatformProfile]] = None,
    probes: Optional[Dict[str, Callable[[], Optional[bool]]]] = None,
    overrides_path: Optional[str] = None,
    use_llm: Optional[bool] = None,
    use_feedback: bool = True,
    use_history: bool = False,
    include_omega: bool = False,
) -> Recommendation:
    profiles = profiles or load_profiles(overrides_path)
    probes = probes if probes is not None else default_probes()
    analysis = analyze(task, use_llm)
    counts = {}
    if use_feedback and not analysis.sensitive:
        try:
            counts = feedback.load()
        except (ValueError, OSError):
            pass  # A damaged local preference file must not prevent routing.
    history = {}
    if use_history and not analysis.sensitive:
        from jarvis_hub import metrics
        try:
            history = metrics.snapshot()["reliability"]
        except (OSError, ValueError):
            pass
    scores: List[PlatformScore] = []
    for pid, profile in profiles.items():
        if pid == "review" or (pid == "omega" and not include_omega):
            continue  # The isolated reviewer is not a normal task runner.
        probe = probes.get(pid)
        try:
            available = probe() if probe else None
        except Exception:
            available = None
        score = score_platform(profile, analysis, available)
        if available is not False and pid in counts:
            delta = feedback.adjustment(counts, pid, analysis.needs)
            updated = round(max(0.0, min(100.0, score.score + delta)), 1)
            if updated != score.score:
                score.reasons.append(f"local feedback {updated - score.score:+.1f} points")
                score.score = updated
        if available is True and pid in history and score.score > 0:
            stats = history[pid]
            wins, losses = stats["successes"], stats["failures"]
            if wins + losses >= 3:
                # Smooth sparse observations and cap influence at five points.
                delta = 5 * (wins - losses) / (wins + losses + 4)
                updated = round(max(0.0, min(100.0, score.score + delta)), 1)
                if updated != score.score:
                    score.reasons.append(f"retained outcomes {updated - score.score:+.1f} points")
                    score.score = updated
            # Latency adjustment: prefer faster providers for quick_chat tasks.
            duration_info = stats.get("duration", {})
            mean_sec = duration_info.get("mean_seconds") if isinstance(duration_info, dict) else None
            if mean_sec is not None and analysis.needs.get("quick_chat", 0) >= 0.5:
                # Cap latency penalty at 3 points for slow providers (>30s mean).
                latency_penalty = min(3.0, max(0.0, (mean_sec - 10.0) / 10.0))
                if latency_penalty > 0:
                    updated = round(max(0.0, score.score - latency_penalty), 1)
                    if updated != score.score:
                        score.reasons.append(f"latency {updated - score.score:+.1f} points")
                        score.score = updated
        scores.append(score)
    scores.sort(key=lambda s: s.score, reverse=True)
    return Recommendation(task=task, analysis=analysis, ranked=scores)
