import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ai_human_detected.session_store import SessionStore
from ai_human_detected.counting import CountingLine
from ai_human_detected.settings import load_settings
from ai_human_detected.web_monitor import WebcamMonitor


class FakeDetector:
    def __init__(self, people_count=24):
        self.people_count = people_count
        self.processed_frames = 0

    def process_tracking_frame(self, frame):
        self.processed_frames += 1
        tracked_people = {
            track_id: (float(10 + track_id), 30.0)
            for track_id in range(1, self.people_count + 1)
        }
        return frame.copy(), self.people_count, tracked_people


class FakeCapture:
    def __init__(self, frames, opened=True):
        self.frames = frames
        self.opened = opened
        self.released = False

    def isOpened(self):
        return self.opened

    def read(self):
        if self.frames:
            return True, self.frames.pop(0)
        return False, None

    def release(self):
        self.released = True


class RepeatingCapture(FakeCapture):
    def __init__(self):
        super().__init__([])

    def read(self):
        time.sleep(0.01)
        return True, np.zeros((64, 64, 3), dtype=np.uint8)


class WebcamMonitorTests(unittest.TestCase):
    def test_worker_publishes_jpeg_and_smoothed_capacity_status(self):
        detector = FakeDetector()
        capture = RepeatingCapture()
        monitor = WebcamMonitor(detector, capacity_limit=30)

        with patch("ai_human_detected.web_monitor.cv2.VideoCapture", return_value=capture):
            monitor.start()
            deadline = time.monotonic() + 2
            status = monitor.get_status()
            while status["processed_frames"] < 10 and time.monotonic() < deadline:
                time.sleep(0.01)
                status = monitor.get_status()
            frame_id, jpeg = monitor.get_latest_frame()
            tracked_ids = status["tracked_ids"]
            monitor.stop()
            status = monitor.get_status()

        self.assertFalse(status["running"])
        self.assertEqual(status["people_count"], 24)
        self.assertEqual(tracked_ids, list(range(1, 25)))
        self.assertEqual(status["smoothed_people_count"], 24)
        self.assertEqual(status["capacity_status"], "NEAR CAPACITY")
        self.assertGreaterEqual(status["processed_frames"], 10)
        self.assertGreater(frame_id, 0)
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertTrue(capture.released)

    def test_start_reports_camera_open_failure(self):
        capture = FakeCapture([], opened=False)
        monitor = WebcamMonitor(FakeDetector())

        with (
            patch("ai_human_detected.web_monitor.cv2.VideoCapture", return_value=capture),
            self.assertRaisesRegex(ValueError, "Could not open webcam"),
        ):
            monitor.start()

        self.assertTrue(capture.released)

    def test_pause_control_requires_running_monitor(self):
        monitor = WebcamMonitor(FakeDetector())

        with self.assertRaisesRegex(RuntimeError, "not running"):
            monitor.set_paused(True)

    def test_capacity_limit_is_persisted_and_locked_during_a_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "settings.json"
            store = SessionStore(Path(temp_dir) / "sessions.sqlite3")
            monitor = WebcamMonitor(
                FakeDetector(),
                session_store=store,
                settings_path=settings_path,
            )

            monitor.set_capacity_limit(45)

            self.assertEqual(monitor.get_status()["capacity_limit"], 45)
            self.assertEqual(load_settings(settings_path).capacity_limit, 45)
            session_id = store.start_session(45, 0)
            monitor._active_session_id = session_id
            with self.assertRaisesRegex(RuntimeError, "during a session"):
                monitor.set_capacity_limit(50)
            self.assertEqual(monitor.get_status()["capacity_limit"], 45)

    def test_line_crossings_are_saved_only_for_the_active_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SessionStore(Path(temp_dir) / "sessions.sqlite3")
            line = CountingLine(0.5, 0.2, 0.5, 0.8, inside_sign=1)
            store.set_counting_line(line)
            monitor = WebcamMonitor(FakeDetector(), session_store=store)
            session_id = store.start_session(30, 0)
            monitor._active_session_id = session_id

            monitor._record_crossings({1: (224, 120)}, 320, 240)
            monitor._record_crossings({1: (224, 120)}, 320, 240)
            monitor._record_crossings({1: (96, 120)}, 320, 240)
            monitor._record_crossings({1: (96, 120)}, 320, 240)

            status = monitor.get_status()
            self.assertEqual(status["entry_count"], 1)
            self.assertEqual(status["exit_count"], 0)
            summary = store.end_session(session_id)
            self.assertEqual(summary.entry_count, 1)
            self.assertEqual(summary.exit_count, 0)

    def test_manual_session_records_samples_and_ends_on_request(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SessionStore(Path(temp_dir) / "sessions.sqlite3")
            capture = RepeatingCapture()
            monitor = WebcamMonitor(FakeDetector(), session_store=store)
            with patch(
                "ai_human_detected.web_monitor.cv2.VideoCapture",
                return_value=capture,
            ):
                monitor.start()
                session_id = monitor.start_session()
                time.sleep(0.15)
                summary = monitor.end_session()
                monitor.stop()

            self.assertEqual(summary.session_id, session_id)
            self.assertGreaterEqual(summary.sample_count, 1)
            self.assertIsNotNone(summary.ended_at)
            self.assertIsNone(monitor.get_status()["active_session_id"])
            self.assertTrue(capture.released)

    def test_weekly_schedule_starts_and_ends_automated_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SessionStore(Path(temp_dir) / "sessions.sqlite3")
            start = datetime(2026, 1, 5, 7, 0).astimezone()
            schedule = store.save_schedule(
                None,
                "Morning shift",
                "07:00",
                "09:30",
                (start.weekday(),),
                True,
            )
            monitor = WebcamMonitor(FakeDetector(), session_store=store)

            monitor._update_scheduled_session(start)
            session_id = monitor.get_status()["active_session_id"]
            monitor._update_scheduled_session(
                datetime(2026, 1, 5, 9, 30).astimezone()
            )

            summary = store.get_summary(session_id)
            self.assertEqual(summary.schedule_id, schedule.schedule_id)
            self.assertIsNotNone(summary.ended_at)
            self.assertIsNone(monitor.get_status()["active_session_id"])

    def test_scheduled_session_can_end_early_without_restarting_that_occurrence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SessionStore(Path(temp_dir) / "sessions.sqlite3")
            start = datetime(2026, 1, 5, 7, 0).astimezone()
            schedule = store.save_schedule(
                None,
                "Morning shift",
                "07:00",
                "09:30",
                (start.weekday(),),
                True,
            )
            monitor = WebcamMonitor(FakeDetector(), session_store=store)

            monitor._update_scheduled_session(start)
            session_id = monitor.get_status()["active_session_id"]
            summary = monitor.end_session()
            monitor._update_scheduled_session(
                start.replace(hour=8, minute=0)
            )

            self.assertEqual(summary.session_id, session_id)
            self.assertEqual(summary.schedule_id, schedule.schedule_id)
            self.assertIsNotNone(summary.ended_at)
            self.assertIsNone(monitor.get_status()["active_session_id"])

            restarted_monitor = WebcamMonitor(FakeDetector(), session_store=store)
            restarted_monitor._update_scheduled_session(
                start.replace(hour=8, minute=0)
            )
            self.assertIsNone(restarted_monitor.get_status()["active_session_id"])

            monitor._update_scheduled_session(start + timedelta(days=7))
            self.assertNotEqual(
                monitor.get_status()["active_session_id"],
                session_id,
            )


if __name__ == "__main__":
    unittest.main()
