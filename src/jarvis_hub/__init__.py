"""jarvis-hub: pick the right agent platform for a task, with pros and cons."""

from jarvis_hub.dispatch import LaunchPlan, RunResult, build_plan, run_plan
from jarvis_hub.profiles import DEFAULT_PROFILES, PlatformProfile, load_profiles
from jarvis_hub.router import Recommendation, analyze_task, recommend

__version__ = "0.2.0"
__all__ = [
    "DEFAULT_PROFILES", "PlatformProfile", "load_profiles",
    "Recommendation", "analyze_task", "recommend",
    "LaunchPlan", "RunResult", "build_plan", "run_plan",
]
