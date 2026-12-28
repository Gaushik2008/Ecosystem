"""Local live-frame lifecycle with actual PNG decoding; no desktop or cloud."""
import io
import unittest
from unittest.mock import patch
try:
    from PIL import Image
except ImportError:
    Image = None
from jarvis_hub import screen


def png(color="white"):
    buf = io.BytesIO()
    Image.new("RGB", (320, 200), color).save(buf, "PNG")
    return buf.getvalue()


@unittest.skipIf(Image is None, "Pillow is required for actual PNG tests")
class LiveScreen(unittest.TestCase):
    def setUp(self):
        screen.forget()
        self.permission = patch.object(screen, "enabled", return_value=True)
        self.permission.start()
        self.addCleanup(self.permission.stop)
        self.addCleanup(screen.forget)
        self.lease = screen.live_start()["id"]

    def test_identical_frames_reuse_context_changed_frames_replace(self):
        first = screen.live_frame(self.lease, png())
        with patch.object(screen, "read_text", return_value=("A readable test document with several words", 99)):
            screen._context(first["id"])
        self.assertEqual(screen.live_frame(self.lease, png()), {"id": first["id"], "changed": False})
        second = screen.live_frame(self.lease, png("blue"))
        self.assertTrue(second["changed"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotIn(first["id"], screen._contexts)
        self.assertNotIn(first["id"], screen._captures)
        self.assertEqual(screen._take(second["id"]), png("blue"))

    def test_stop_and_clear_discard_and_reject(self):
        screen.live_frame(self.lease, png())
        screen.live_stop(self.lease)
        self.assertFalse(screen._captures)
        with self.assertRaises(screen.ScreenError):
            screen.live_frame(self.lease, png())
        new = screen.live_start()["id"]
        screen.forget()
        with self.assertRaises(screen.ScreenError):
            screen.live_heartbeat(new)

    def test_expiry_clears_context(self):
        screen.live_frame(self.lease, png())
        with screen._lock:
            screen._live["until"] = 0
        screen._expire_live(self.lease)
        self.assertFalse(screen._live)
        self.assertFalse(screen._captures)

    def test_revoke_and_invalid_image(self):
        with self.assertRaises(screen.ScreenError):
            screen.live_frame(self.lease, b"invalid")
        with patch.object(screen, "enabled", return_value=False):
            with self.assertRaises(screen.ScreenError):
                screen.live_frame(self.lease, png())
            with self.assertRaises(screen.ScreenError):
                screen.live_start()
        self.assertFalse(screen._captures)

    def test_manual_capture_invalidates_live_lease(self):
        with patch.object(screen, "_portal", return_value=png()):
            screen.capture()
        with self.assertRaises(screen.ScreenError):
            screen.live_heartbeat(self.lease)

    def test_cancelled_frame_is_not_retained(self):
        with self.assertRaises(screen.ScreenError):
            screen.live_frame(self.lease, png(), cancelled=lambda: True)
        self.assertFalse(screen._captures)
