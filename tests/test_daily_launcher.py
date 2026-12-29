import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from jarvis_hub import daily


class DailyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_both(self):
        pet = self.root / "Desktop/Gaushik/Projects/DesktopAssistant"
        pet.mkdir(parents=True)
        (pet / "package.json").touch()
        with patch.object(Path, "home", return_value=self.root), patch("sys.argv", ["jarvis"]), patch.dict("os.environ", {}, clear=True), patch(
            "jarvis_hub.stack.daily_services", return_value=[]
        ), patch("jarvis_hub.cli.main") as launch:
            daily.main()
            launch.assert_called_once_with(["start", "--doit-dir", str(pet)])

    def test_explicit_args(self):
        for args in [["stop"], ["start", "--doit-dir", "/custom"]]:
            with patch("sys.argv", ["jarvis", *args]), patch("jarvis_hub.cli.main") as launch:
                daily.main()
                launch.assert_called_once_with(args)
