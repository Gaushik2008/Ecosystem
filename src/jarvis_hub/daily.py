"""Start the dashboard and EMO with jarvis, using the normal hub home."""
from pathlib import Path
import sys


def main():
    args = sys.argv[1:] or ["start"]
    if args[0].startswith("-") and args[0] not in ("--help", "-h"):
        args.insert(0, "start")
    root = Path.home()
    from jarvis_hub import cli, stack
    if args[0] == "start" and not any(a.split("=")[0] == "--doit-dir" for a in args):
        if not any(s.name == "doit" for s in stack.daily_services(None)):
            pet = root / "Desktop/Gaushik/Projects/DesktopAssistant"
            if (pet / "package.json").is_file():
                args.extend(["--doit-dir", str(pet)])
    return cli.main(args)
