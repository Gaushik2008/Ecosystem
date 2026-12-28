"""Offline regression checks for explicit web/NVIDIA commands."""
import threading
import unittest
from unittest.mock import patch

from jarvis_hub import chat_commands, dashboard_sessions, nim


class PublicCommandsTest(unittest.TestCase):
    def test_parse_is_explicit(self):
        self.assertIsNone(chat_commands.parse("Can you access the internet?"))
        self.assertEqual(chat_commands.parse("Search the web for Python docs"), ("web", "Python docs"))
        self.assertEqual(chat_commands.parse("Ask NVIDIA: binary search"), ("nvidia", "binary search"))

    def test_private_or_empty_never_uses_network(self):
        with patch.object(chat_commands, "_search") as web, patch.object(nim, "chat") as cloud:
            for query in ("", "my files", "password abc", "user@example.com", "https://example.com", "read my screenshot"):
                for name in ("web", "nvidia"):
                    _, output = chat_commands.execute((name, query), threading.Event())
                    self.assertIn("Nothing was sent", output)
            web.assert_not_called()
            cloud.assert_not_called()

    def test_search_result_only(self):
        with patch.object(chat_commands, "_search", return_value=[("Python Docs", "https://docs.python.org/")]) as web:
            provider, output = chat_commands.execute(("web", "Python docs"), threading.Event())
            web.assert_called_once_with("Python docs")
            self.assertEqual(provider, "DuckDuckGo")
            self.assertIn("https://docs.python.org/", output)

    def test_parser_handles_redirect_and_rejects_javascript(self):
        parser = chat_commands._Results()
        parser.feed('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F">Python <b>Docs</b></a>'
                    '<a class="result__a" href="javascript:alert(1)">Bad</a>')
        self.assertEqual(parser.results, [("Python Docs", "https://docs.python.org/")])

    def test_nvidia_requires_existing_router_permission(self):
        with patch.object(chat_commands.model_router, "route", return_value={"local": True}), patch.object(nim, "chat") as cloud:
            _, output = chat_commands.execute(("nvidia", "binary search"), threading.Event())
            cloud.assert_not_called()
            self.assertIn("Nothing was sent", output)
        decision = {"local": False, "provider": "nvidia", "model": "test-model"}
        with patch.object(chat_commands.model_router, "route", return_value=decision), patch.object(nim, "chat", return_value=nim.NimResult(True, "Answer")) as cloud:
            self.assertEqual(chat_commands.execute(("nvidia", "binary search"), threading.Event()), ("test-model", "Answer"))
            cloud.assert_called_once_with("binary search", approve=True, model="test-model", timeout=20, max_tokens=1024)

    def test_cancelled_before_network(self):
        stop = threading.Event()
        stop.set()
        with patch.object(chat_commands, "_search") as web:
            self.assertEqual(chat_commands.execute(("web", "Python docs"), stop), (None, ""))
            web.assert_not_called()

    def test_sessions_do_not_forward_history_or_extract(self):
        sessions = dashboard_sessions.Sessions()
        done = threading.Event()
        def execute(command, stop):
            self.assertEqual(command, ("web", "Python docs"))
            done.set()
            return "DuckDuckGo", "Public results"
        with patch.object(chat_commands, "execute", side_effect=execute) as command, patch.object(sessions, "_maybe_extract") as extract:
            sid = sessions.create()["id"]
            sessions.submit(sid, "search the web for Python docs", "chat")
            self.assertTrue(done.wait(2))
            import time
            deadline = time.monotonic() + 2
            while sessions.get(sid)["turns"][-1]["state"] == "running" and time.monotonic() < deadline:
                time.sleep(.01)
            turn = sessions.get(sid)["turns"][-1]
            self.assertEqual(turn["state"], "succeeded")
            self.assertEqual(turn["public_command"], "web")
            command.assert_called_once()
            # A public turn must never enter automatic memory extraction.
            extract.assert_not_called()
        sessions.close()


if __name__ == "__main__":
    unittest.main()
