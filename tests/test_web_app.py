import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from ai_human_detected.capacity import CapacityStatus
from ai_human_detected.session_store import SessionStore
from ai_human_detected.web_app import create_web_app


class FakeWebMonitor:
    def __init__(self, store):
        self.store = store
        self.running = True
        self.paused = False
        self.active_session_id = None
        self.active_schedule_id = None

    def start(self):
        self.running = True

    def stop(self):
        self.running = False
        if self.active_session_id is not None:
            self.store.end_session(self.active_session_id)
            self.active_session_id = None
            self.active_schedule_id = None

    def get_status(self):
        return {
            "running": self.running,
            "paused": self.paused,
            "people_count": 8,
            "tracked_ids": [1, 2, 3],
            "entry_count": 0,
            "exit_count": 0,
            "counting_line_configured": self.store.get_counting_line() is not None,
            "smoothed_people_count": 8,
            "capacity_limit": 30,
            "capacity_status": CapacityStatus.NORMAL.value,
            "fps": 12.0,
            "processed_frames": 20,
            "message": "Camera connected",
            "active_session_id": self.active_session_id,
            "active_schedule_id": self.active_schedule_id,
        }

    def set_paused(self, paused):
        self.paused = paused

    def start_session(self):
        if not self.running:
            raise RuntimeError("The webcam monitor is not running.")
        if self.active_session_id is not None:
            raise RuntimeError("A monitoring session is already active.")
        self.active_session_id = self.store.start_session(30, 0)
        return self.active_session_id

    def end_session(self):
        if self.active_session_id is None:
            raise RuntimeError("There is no active monitoring session.")
        summary = self.store.end_session(
            self.active_session_id,
            cancel_schedule_occurrence=self.active_schedule_id is not None,
        )
        self.active_session_id = None
        self.active_schedule_id = None
        return summary

    def get_counting_line(self):
        return self.store.get_counting_line()

    def set_counting_line(self, line):
        if self.active_session_id is not None:
            raise RuntimeError("The counting line cannot change during a session.")
        self.store.set_counting_line(line)

    def list_sessions(self, limit=20):
        return self.store.list_sessions(limit)

    def list_schedules(self):
        return self.store.list_schedules()

    def schedule_has_sessions(self, schedule_id):
        return self.store.schedule_has_sessions(schedule_id)

    def save_schedule(
        self,
        schedule_id,
        name,
        start_time,
        end_time,
        weekdays,
        enabled,
    ):
        return self.store.save_schedule(
            schedule_id,
            name,
            start_time,
            end_time,
            weekdays,
            enabled,
        )

    def delete_schedule(self, schedule_id):
        self.store.delete_schedule(schedule_id)

    def export_csv(self):
        return self.store.export_csv()

    def get_latest_frame(self):
        return 0, None


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = SessionStore(Path(self.temp_dir.name) / "sessions.sqlite3")
        self.monitor = FakeWebMonitor(self.store)
        self.client_context = TestClient(create_web_app(None, monitor=self.monitor))
        self.client = self.client_context.__enter__()
        self.addCleanup(self.client_context.__exit__, None, None, None)

    def test_manual_session_lifecycle_and_history_endpoints(self):
        start_response = self.client.post("/api/sessions")
        self.assertEqual(start_response.status_code, 200)
        session_id = start_response.json()["session_id"]
        self.assertEqual(start_response.json()["active_session_id"], session_id)
        self.assertEqual(start_response.json()["tracked_ids"], [1, 2, 3])
        self.assertEqual(self.client.post("/api/sessions").status_code, 409)

        self.store.record_sample(
            session_id,
            8,
            30,
            0,
            CapacityStatus.NORMAL,
        )
        end_response = self.client.post("/api/sessions/end")
        self.assertEqual(end_response.status_code, 200)
        self.assertEqual(end_response.json()["session_id"], session_id)
        self.assertEqual(end_response.json()["sample_count"], 1)
        self.assertEqual(end_response.json()["entry_count"], 0)
        self.assertEqual(end_response.json()["exit_count"], 0)
        self.assertIsNotNone(end_response.json()["ended_at"])

        history = self.client.get("/api/sessions")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()[0]["session_id"], session_id)
        self.assertEqual(self.client.get("/api/sessions?limit=101").status_code, 400)

    def test_counting_line_can_be_configured_and_is_locked_during_a_session(self):
        payload = {
            "x1": 0.5,
            "y1": 0.2,
            "x2": 0.5,
            "y2": 0.8,
            "inside_sign": 1,
        }
        self.assertIsNone(self.client.get("/api/counting-line").json()["line"])
        saved = self.client.put("/api/counting-line", json=payload)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["line"], payload)
        self.assertEqual(
            self.client.put(
                "/api/counting-line",
                json={**payload, "x2": 0.5, "y2": 0.22},
            ).status_code,
            400,
        )

        self.client.post("/api/sessions")
        self.assertEqual(self.client.put("/api/counting-line", json=payload).status_code, 409)
        self.assertEqual(self.client.delete("/api/counting-line").status_code, 409)
        self.client.post("/api/sessions/end")
        self.assertEqual(self.client.delete("/api/counting-line").status_code, 204)
        self.assertIsNone(self.client.get("/api/counting-line").json()["line"])

    def test_schedule_create_update_overlap_and_delete(self):
        payload = {
            "name": "Ca trua",
            "start_time": "11:00",
            "end_time": "14:00",
            "weekdays": [0, 1, 2, 3, 4],
            "enabled": True,
        }
        created = self.client.post("/api/schedules", json=payload)
        self.assertEqual(created.status_code, 200)
        saved = created.json()
        self.assertEqual(saved["name"], "Ca trua")
        self.assertEqual(saved["weekdays"], [0, 1, 2, 3, 4])
        self.assertEqual(len(self.client.get("/api/schedules").json()), 1)
        self.assertFalse(self.client.get("/api/schedules").json()[0]["has_sessions"])

        conflict = self.client.post(
            "/api/schedules",
            json={
                **payload,
                "name": "Ca giao nhau",
                "start_time": "13:00",
                "end_time": "15:00",
            },
        )
        self.assertEqual(conflict.status_code, 400)

        updated = self.client.post(
            "/api/schedules",
            json={**payload, "schedule_id": saved["schedule_id"], "enabled": False},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertFalse(updated.json()["enabled"])
        self.assertEqual(
            self.client.delete(f"/api/schedules/{saved['schedule_id']}").status_code,
            204,
        )

    def test_schedule_with_session_history_cannot_be_deleted(self):
        schedule = self.store.save_schedule(
            None,
            "Ca toi",
            "18:00",
            "22:00",
            (0,),
            True,
        )
        self.store.start_session(
            30,
            0,
            started_at=datetime.now(timezone.utc) - timedelta(hours=1),
            schedule_id=schedule.schedule_id,
        )

        response = self.client.delete(f"/api/schedules/{schedule.schedule_id}")

        self.assertEqual(response.status_code, 409)
        self.assertIn("session history", response.json()["detail"])
        self.assertTrue(self.client.get("/api/schedules").json()[0]["has_sessions"])

    def test_csv_report_is_downloadable(self):
        session_id = self.store.start_session(30, 0)
        self.store.record_sample(
            session_id,
            8,
            30,
            0,
            CapacityStatus.NORMAL,
        )
        self.store.end_session(session_id)

        response = self.client.get("/api/reports/sessions.csv")

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertIn("session_id", response.text)
        self.assertIn(str(session_id), response.text)

    def test_scheduled_session_can_be_ended_and_exported_before_schedule_end(self):
        schedule = self.store.save_schedule(
            None,
            "Ca trua",
            "11:00",
            "14:00",
            (0,),
            True,
        )
        session_id = self.store.start_session(30, 0, schedule_id=schedule.schedule_id)
        self.monitor.active_session_id = session_id
        self.monitor.active_schedule_id = schedule.schedule_id

        end_response = self.client.post("/api/sessions/end")
        export_response = self.client.get("/api/reports/sessions.csv")

        self.assertEqual(end_response.status_code, 200)
        self.assertEqual(end_response.json()["session_id"], session_id)
        self.assertEqual(end_response.json()["schedule_id"], schedule.schedule_id)
        self.assertIsNotNone(end_response.json()["ended_at"])
        self.assertEqual(export_response.status_code, 200)
        self.assertIn(str(session_id), export_response.text)


if __name__ == "__main__":
    unittest.main()
