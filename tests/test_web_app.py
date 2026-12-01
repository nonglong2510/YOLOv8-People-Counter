import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from ai_human_detected.capacity import CapacityStatus
from ai_human_detected.customer_store import CustomerStore
from ai_human_detected.session_store import SessionStore
from ai_human_detected.web_app import create_web_app


class FakeWebMonitor:
    def __init__(self, store):
        self.store = store
        self.running = True
        self.paused = False
        self.active_session_id = None
        self.active_schedule_id = None
        self.capacity_limit = 30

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
            "capacity_limit": self.capacity_limit,
            "capacity_status": CapacityStatus.NORMAL.value,
            "fps": 12.0,
            "processed_frames": 20,
            "message": "Camera connected",
            "active_session_id": self.active_session_id,
            "active_schedule_id": self.active_schedule_id,
        }

    def set_paused(self, paused):
        self.paused = paused

    def set_capacity_limit(self, capacity_limit):
        if self.active_session_id is not None:
            raise RuntimeError("Capacity cannot change during a session.")
        if type(capacity_limit) is not int or capacity_limit <= 0:
            raise ValueError("Capacity limit must be a positive integer.")
        self.capacity_limit = capacity_limit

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

    def get_report(self, days=7):
        return self.store.get_report(days)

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
        self.customer_store = CustomerStore(self.store.path)
        self.monitor = FakeWebMonitor(self.store)
        self.client_context = TestClient(
            create_web_app(
                None,
                monitor=self.monitor,
                customer_store=self.customer_store,
            )
        )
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

    def test_capacity_settings_update_and_session_guard(self):
        response = self.client.put(
            "/api/settings/capacity",
            json={"capacity_limit": 45},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["capacity_limit"], 45)
        self.assertEqual(
            self.client.put(
                "/api/settings/capacity",
                json={"capacity_limit": 0},
            ).status_code,
            400,
        )
        self.client.post("/api/sessions")
        self.assertEqual(
            self.client.put(
                "/api/settings/capacity",
                json={"capacity_limit": 50},
            ).status_code,
            409,
        )

    def test_loyalty_members_require_consent_and_track_welcome_and_fifth_visit_offers(self):
        no_consent = self.client.post(
            "/api/customers",
            json={"member_code": "rm-101", "consent": False},
        )
        self.assertEqual(no_consent.status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/customers",
                json={"member_code": "invalid code", "consent": True},
            ).status_code,
            400,
        )

        created = self.client.post(
            "/api/customers",
            json={
                "member_code": "rm-101",
                "display_name": "  Khách quen  ",
                "consent": True,
            },
        )
        self.assertEqual(created.status_code, 201)
        member = created.json()
        self.assertEqual(member["member_code"], "RM-101")
        self.assertEqual(member["display_name"], "Khách quen")
        self.assertEqual(member["visit_count"], 0)
        self.assertIsNotNone(member["consented_at"])
        self.assertEqual(
            self.client.post(
                "/api/customers",
                json={"member_code": "RM-101", "consent": True},
            ).status_code,
            409,
        )

        offers = []
        for _ in range(5):
            response = self.client.post(f"/api/customers/{member['member_id']}/visits")
            self.assertEqual(response.status_code, 201)
            offers.append(response.json()["offer_type"])
        self.assertEqual(offers, ["welcome", None, None, None, "loyalty"])

        updated = self.client.put(
            f"/api/customers/{member['member_id']}",
            json={"display_name": "Khách A"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["visit_count"], 5)
        self.assertEqual(updated.json()["last_offer_type"], "loyalty")
        self.assertEqual(
            [visit["visit_number"] for visit in self.client.get(
                f"/api/customers/{member['member_id']}/visits"
            ).json()],
            [5, 4, 3, 2, 1],
        )
        self.assertEqual(
            self.client.get("/api/customers?query=RM-101").json()[0]["display_name"],
            "Khách A",
        )

        deleted = self.client.delete(f"/api/customers/{member['member_id']}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/api/customers").json(), [])
        self.assertEqual(
            self.client.get(f"/api/customers/{member['member_id']}/visits").status_code,
            404,
        )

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

    def test_report_summary_endpoint_validates_range_and_returns_daily_totals(self):
        session_id = self.store.start_session(30, 0)
        started_at = self.store.get_summary(session_id).started_at
        self.store.record_sample(
            session_id,
            12,
            30,
            0,
            CapacityStatus.NORMAL,
            started_at,
        )
        self.store.record_crossing(session_id, "entry")
        self.store.end_session(session_id, started_at + timedelta(seconds=1))

        response = self.client.get("/api/reports/summary?days=7")
        report = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(report["session_count"], 1)
        self.assertEqual(report["demo_session_count"], 0)
        self.assertEqual(report["entry_count"], 1)
        self.assertEqual(report["exit_count"], 0)
        self.assertEqual(report["peak_people"], 12)
        self.assertEqual(len(report["daily"]), 7)
        self.assertEqual(self.client.get("/api/reports/summary?days=0").status_code, 400)
        self.assertEqual(
            self.client.get("/api/reports/summary?days=366").status_code,
            400,
        )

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
