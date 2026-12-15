"""Decodificación de cuadros sintéticos, sin usar la cámara ni la red."""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from visor_camaras.video import SecureVideoCapture, VideoWorker


class VideoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = str(Path(folder.name) / "local.avi")
        writer = cv2.VideoWriter(self.file, cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
        self.assertTrue(writer.isOpened())
        try:
            for i in range(30):
                writer.write(np.full((240, 320, 3), (i, 10, 224), dtype=np.uint8))
        finally:
            writer.release()

    def test_ffmpeg_video(self):
        event = threading.Event()
        capture = SecureVideoCapture(self.file, event)
        try:
            for _ in range(6):
                ok, frame = capture.read()
                self.assertTrue(ok)
                self.assertEqual(frame.shape, (240, 320, 3))
                self.assertGreater(frame[10, 10, 2], 200)
        finally:
            capture.release()
        self.assertIsNotNone(capture._process.poll())

    def test_generic_video(self):
        ready = threading.Event()
        def status(value):
            if value.level == "online":
                ready.set()
        worker = VideoWorker("generica", lambda: self.file, status)
        try:
            worker.start()
            self.assertTrue(ready.wait(10))
            self.assertIsNotNone(worker.frames.get())
        finally:
            worker.stop()

    def test_renew_expired_arlo_video_without_waiting_for_login(self):
        frame = np.zeros((24, 32, 3), dtype=np.uint8)
        source = Mock(return_value="local")
        source.unavailable = False
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.side_effect = [(True, frame), (True, frame)] + [(False, None)] * 4
        worker = VideoWorker("arlo2", source, Mock())
        with patch.object(worker, "_open", return_value=capture), \
             patch("visor_camaras.video.time.monotonic", side_effect=[1, 32]), \
             patch.object(worker, "_wait", side_effect=lambda delay: delay >= 1) as wait:
            worker._run()
        self.assertEqual(wait.call_args.args[0], 1)
        capture.release.assert_called_once()
        source.invalidate.assert_called_once()

    def test_short_interruption_does_not_accumulate_offline_delay(self):
        frame = np.zeros((24, 32, 3), dtype=np.uint8)
        source = Mock(return_value="local")
        source.unavailable = False
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.side_effect = [(True, frame)] * 9 + [(False, None)] * 4
        worker = VideoWorker("arlo1", source, Mock())
        with patch.object(worker, "_open", return_value=capture), \
             patch("visor_camaras.video.time.monotonic", side_effect=range(1, 10)), \
             patch.object(worker, "_wait", side_effect=lambda delay: delay >= 1) as wait:
            worker._run()
        self.assertEqual(wait.call_args.args[0], 4)
        source.invalidate.assert_called_once()

    def test_secure_stream_is_interruptible(self):
        event = threading.Event()
        proc = Mock()
        proc.poll.return_value = None
        closed = threading.Event()
        proc.terminate.side_effect = closed.set
        with patch("visor_camaras.video.subprocess.Popen", return_value=proc) as popen:
            capture = SecureVideoCapture("rtsps://example.invalid/test", event)
            try:
                event.set()
                self.assertTrue(closed.wait(3))
                self.assertIn("-rtsp_transport", popen.call_args.args[0])
            finally:
                capture.release()


if __name__ == "__main__":
    unittest.main()
