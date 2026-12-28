"""Regression tests for cancelled/revoked captures; no physical screen or network."""
import unittest
from unittest.mock import patch
from jarvis_hub import screen

class ScreenLifecycle(unittest.TestCase):
    def setUp(self):
        screen.forget()
        self.permission = patch.object(screen, "enabled", return_value=True)
        self.permission.start()
        self.addCleanup(self.permission.stop)
        self.addCleanup(screen.forget)

    def test_revoke_while_portal_is_open_drops_capture(self):
        def portal(_select):
            screen.forget()
            return b"image"
        with patch.object(screen, "_portal", side_effect=portal):
            with self.assertRaises(screen.ScreenError) as caught:
                screen.capture()
            self.assertEqual(caught.exception.status, 499)
        self.assertFalse(screen._captures)

    def test_disconnected_capture_is_dropped(self):
        with patch.object(screen, "_portal", return_value=b"image"):
            with self.assertRaises(screen.ScreenError) as caught:
                screen.capture(cancelled=lambda: True)
            self.assertEqual(caught.exception.status, 499)
        self.assertFalse(screen._captures)

    def test_clear_during_ocr_does_not_restore_context(self):
        with patch.object(screen, "_portal", return_value=b"image"):
            key = screen.capture()
        def read(_png):
            screen.forget()
            return "There is sufficient readable text for this test", 95
        with patch.object(screen, "read_text", side_effect=read):
            with self.assertRaises(screen.ScreenError) as caught:
                screen.prepare(key)
            self.assertEqual(caught.exception.status, 499)
        self.assertFalse(screen._contexts)

    def test_cancel_after_ocr_does_not_leave_context(self):
        with patch.object(screen, "_portal", return_value=b"image"):
            key = screen.capture()
        with patch.object(screen, "read_text", return_value=("There is sufficient readable text for this test", 95)):
            with self.assertRaises(screen.ScreenError) as caught:
                screen.prepare(key, cancelled=lambda: True)
            self.assertEqual(caught.exception.status, 499)
        self.assertFalse(screen._contexts)

if __name__ == "__main__":
    unittest.main()



def test_deferred_ocr_cannot_restore_revoked_context():
    import threading
    began, release, finished = threading.Event(), threading.Event(), threading.Event()
    original = screen._read_context
    def wrapped(key):
        try:
            return original(key)
        finally:
            finished.set()
    screen.forget()
    try:
        with patch.object(screen, "enabled", return_value=True), patch.object(screen, "_portal", return_value=b"image"):
            key = screen.capture()

            def read(_png):
                began.set()
                assert release.wait(5)
                return "There is sufficient readable text for this test", 99

            with patch.object(screen, "read_text", side_effect=read), patch.object(screen, "_read_context", side_effect=wrapped):
                assert screen.prepare_background(key)["pending"]
                assert began.wait(2)
                event = screen._preparing[key]
                screen.forget()
                release.set()
                assert event.wait(2) and finished.wait(2)
                with patch.object(screen, "enabled", return_value=False):
                    with unittest.TestCase().assertRaises(screen.ScreenError):
                        screen.ask(key, "What is on screen?")
                assert key not in screen._contexts
    finally:
        release.set()
        screen.forget()
