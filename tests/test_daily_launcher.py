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


def test_find_desktop_assistant_uses_env_and_finds_nested_folder(tmp_path):
    nested = tmp_path / "Desktop" / "Gaushik" / "Projects" / "DesktopAssistant"
    nested.mkdir(parents=True)
    (nested / "package.json").write_text('{"name": "desktopassistant"}')
    decoy = tmp_path / "Desktop" / "Other" / "node_modules" / "DesktopAssistant"
    decoy.mkdir(parents=True)
    (decoy / "package.json").write_text('{"name": "decoy"}')
    with patch.object(Path, "home", return_value=tmp_path), patch.dict("os.environ", {}, clear=True), \
            patch("jarvis_hub.stack.default_state_dir", return_value=tmp_path / "state"):
        assert daily.find_desktop_assistant() == nested.resolve()


def test_find_desktop_assistant_prefers_configured_path(tmp_path):
    configured = tmp_path / "custom-emo"
    configured.mkdir()
    (configured / "package.json").write_text('{"name": "emo"}')
    with patch.dict("os.environ", {"JARVIS_HUB_DOIT_DIR": str(configured)}, clear=True), \
            patch("jarvis_hub.stack.default_state_dir", return_value=tmp_path / "state"):
        assert daily.find_desktop_assistant() == configured.resolve()


def test_status_and_restart_are_routed_without_starting_anything():
    with patch("sys.argv", ["jarvis", "status", "--json"]), patch("jarvis_hub.daily.lifecycle_status", return_value=0) as status, \
            patch("jarvis_hub.cli.main") as launch:
        assert daily.main() == 0
        status.assert_called_once_with(True)
        launch.assert_not_called()
    with patch("sys.argv", ["jarvis", "restart", "--no-browser"]), patch("jarvis_hub.daily._restart", return_value=0) as restart, \
            patch("jarvis_hub.cli.main") as launch:
        assert daily.main() == 0
        restart.assert_called_once_with(True, None)
        launch.assert_not_called()


def test_ensure_ollama_leaves_healthy_service_alone():
    with patch("jarvis_hub.stack.probe", return_value=200), patch("jarvis_hub.stack.up") as up:
        assert daily.ensure_ollama() is None
        up.assert_not_called()


def test_restart_stops_owned_services_before_launching():
    order = []
    with patch("jarvis_hub.stack.down", side_effect=lambda **kw: order.append(("down", kw)) or []) , \
            patch("jarvis_hub.daily.ensure_ollama", return_value=None), \
            patch("jarvis_hub.daily.find_desktop_assistant", return_value="/apps/DesktopAssistant"), \
            patch("jarvis_hub.stack.daily_services", return_value=[]), \
            patch("jarvis_hub.cli.main", side_effect=lambda args: order.append(("start", args)) or 0):
        assert daily._restart(no_browser=True) == 0
    assert order == [("down", {"only": ["doit", "dashboard"]}),
                     ("start", ["start", "--no-browser", "--doit-dir", "/apps/DesktopAssistant"])]


def test_restart_preserves_explicit_doit_dir_and_start_uses_discovery():
    order = []
    with patch("jarvis_hub.stack.down", return_value=[]), \
            patch("jarvis_hub.daily.ensure_ollama", return_value=None), \
            patch("jarvis_hub.daily.find_desktop_assistant") as find, \
            patch("jarvis_hub.cli.main", side_effect=lambda args: order.append(args) or 0):
        assert daily._restart(no_browser=False, doit_dir="/custom/EMO") == 0
    assert order == [["start", "--doit-dir", "/custom/EMO"]]
    find.assert_not_called()
    order.clear()
    with patch("sys.argv", ["jarvis", "start", "--no-browser"]), \
            patch("jarvis_hub.stack.daily_services", return_value=[]), \
            patch("jarvis_hub.daily.find_desktop_assistant", return_value=Path("/apps/DesktopAssistant")), \
            patch("jarvis_hub.daily.ensure_ollama", return_value=None), \
            patch("jarvis_hub.cli.main", side_effect=lambda args: order.append(args) or 0):
        assert daily.main() == 0
    assert order == [["start", "--no-browser", "--doit-dir", "/apps/DesktopAssistant"]]
