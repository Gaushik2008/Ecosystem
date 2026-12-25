"""Local briefing derived from measured system health, without model inference."""
from datetime import datetime
from .jarvis_health import snapshot, alerts

def briefing(now=None):
    now = now or datetime.now().astimezone()
    report = snapshot()
    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 18 else "Good evening"
    lines = [f"{greeting}. It is {now.strftime('%H:%M')}."]
    memory = report["memory"]
    if memory is not None:
        lines.append(f"Memory usage is {memory['used_percent']} percent.")
    else:
        lines.append("Memory usage is unavailable.")
    disk = report["disk"]["used_percent"]
    if disk is not None:
        lines.append(f"Storage usage is {disk} percent.")
    warnings = alerts(report)
    if warnings:
        lines.append("Resource warning: " + ", ".join(item["metric"] for item in warnings) + ".")
    else:
        lines.append("No threshold alerts among available resource measurements.")
    return {"text": " ".join(lines), "health": report, "alerts": warnings}
