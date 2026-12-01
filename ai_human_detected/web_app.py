import sqlite3
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Protocol

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, StrictBool, StrictInt

from ai_human_detected.counting import CountingLine
from ai_human_detected.customer_store import (
    CustomerStore,
    DuplicateMemberCodeError,
    LoyaltyMember,
    LoyaltyMemberNotFoundError,
    LoyaltyVisit,
)
from ai_human_detected.detector import PersonDetector
from ai_human_detected.session_store import SessionReport, SessionSummary, WeeklySchedule
from ai_human_detected.web_monitor import WebcamMonitor

WEB_ROOT = Path(__file__).parent / "web"


class ScheduleRequest(BaseModel):
    schedule_id: int | None = None
    name: str
    start_time: str
    end_time: str
    weekdays: list[int]
    enabled: bool = True


class CountingLineRequest(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    inside_sign: Literal[-1, 1]


class CapacitySettingsRequest(BaseModel):
    capacity_limit: StrictInt


class LoyaltyMemberRequest(BaseModel):
    member_code: str
    display_name: str | None = None
    consent: StrictBool


class LoyaltyMemberUpdateRequest(BaseModel):
    display_name: str | None = None


class WebMonitor(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def get_status(self) -> dict[str, object]: ...

    def set_paused(self, paused: bool) -> None: ...

    def set_capacity_limit(self, capacity_limit: int) -> None: ...

    def list_sessions(self, limit: int = 20) -> list[SessionSummary]: ...

    def start_session(self) -> int: ...

    def end_session(self) -> SessionSummary: ...

    def get_counting_line(self) -> CountingLine | None: ...

    def set_counting_line(self, line: CountingLine | None) -> None: ...

    def list_schedules(self) -> list[WeeklySchedule]: ...

    def schedule_has_sessions(self, schedule_id: int) -> bool: ...

    def save_schedule(
        self,
        schedule_id: int | None,
        name: str,
        start_time: str,
        end_time: str,
        weekdays: tuple[int, ...],
        enabled: bool,
    ) -> WeeklySchedule: ...

    def delete_schedule(self, schedule_id: int) -> None: ...

    def export_csv(self) -> Path: ...

    def get_report(self, days: int = 7) -> SessionReport: ...

    def get_latest_frame(self) -> tuple[int, bytes | None]: ...


def _session_response(summary: SessionSummary) -> dict[str, object]:
    return {
        "session_id": summary.session_id,
        "started_at": summary.started_at.isoformat(),
        "ended_at": summary.ended_at.isoformat() if summary.ended_at else None,
        "capacity_limit": summary.capacity_limit,
        "camera_index": summary.camera_index,
        "sample_count": summary.sample_count,
        "average_people": summary.average_people,
        "peak_people": summary.peak_people,
        "near_capacity_seconds": summary.near_capacity_seconds,
        "at_or_over_capacity_seconds": summary.at_or_over_capacity_seconds,
        "observed_seconds": summary.observed_seconds,
        "entry_count": summary.entry_count,
        "exit_count": summary.exit_count,
        "schedule_id": summary.schedule_id,
        "demo_batch_id": summary.demo_batch_id,
    }


def _counting_line_response(line: CountingLine | None) -> dict[str, object] | None:
    if line is None:
        return None
    return {
        "x1": line.x1,
        "y1": line.y1,
        "x2": line.x2,
        "y2": line.y2,
        "inside_sign": line.inside_sign,
    }


def _schedule_response(schedule: WeeklySchedule) -> dict[str, object]:
    return {
        "schedule_id": schedule.schedule_id,
        "name": schedule.name,
        "start_time": schedule.start_time.strftime("%H:%M"),
        "end_time": schedule.end_time.strftime("%H:%M"),
        "weekdays": list(schedule.weekdays),
        "enabled": schedule.enabled,
    }


def _loyalty_member_response(member: LoyaltyMember) -> dict[str, object]:
    return {
        "member_id": member.member_id,
        "member_code": member.member_code,
        "display_name": member.display_name,
        "consented_at": member.consented_at.isoformat(),
        "created_at": member.created_at.isoformat(),
        "visit_count": member.visit_count,
        "last_visit_at": (
            member.last_visit_at.isoformat() if member.last_visit_at else None
        ),
        "last_offer_type": member.last_offer_type,
    }


def _loyalty_visit_response(visit: LoyaltyVisit) -> dict[str, object]:
    return {
        "visit_id": visit.visit_id,
        "member_id": visit.member_id,
        "visit_number": visit.visit_number,
        "visited_at": visit.visited_at.isoformat(),
        "offer_type": visit.offer_type,
    }


def _report_response(report: SessionReport) -> dict[str, object]:
    return {
        "start_date": report.start_date.isoformat(),
        "end_date": report.end_date.isoformat(),
        "session_count": report.session_count,
        "demo_session_count": report.demo_session_count,
        "entry_count": report.entry_count,
        "exit_count": report.exit_count,
        "sample_count": report.sample_count,
        "average_people": report.average_people,
        "peak_people": report.peak_people,
        "daily": [
            {
                "date": item.report_date.isoformat(),
                "session_count": item.session_count,
                "demo_session_count": item.demo_session_count,
                "entry_count": item.entry_count,
                "exit_count": item.exit_count,
                "sample_count": item.sample_count,
                "average_people": item.average_people,
                "peak_people": item.peak_people,
            }
            for item in report.daily
        ],
    }


def create_web_app(
    detector: PersonDetector | None,
    camera_index: int = 0,
    capacity_limit: int = 30,
    monitor: WebMonitor | None = None,
    customer_store: CustomerStore | None = None,
) -> FastAPI:
    if monitor is None:
        if detector is None:
            raise ValueError("A detector is required when no webcam monitor is provided.")
        webcam_monitor = WebcamMonitor(
            detector,
            camera_index=camera_index,
            capacity_limit=capacity_limit,
        )
    else:
        webcam_monitor = monitor
    loyalty_store = customer_store if customer_store is not None else CustomerStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        webcam_monitor.start()
        app.state.webcam_monitor = webcam_monitor
        try:
            yield
        finally:
            webcam_monitor.stop()

    app = FastAPI(title="Restaurant People Counter", lifespan=lifespan)

    def get_monitor(request: Request) -> WebcamMonitor:
        return request.app.state.webcam_monitor

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_ROOT / "index.html")

    @app.get("/api/status")
    def status(request: Request) -> dict[str, object]:
        return get_monitor(request).get_status()

    @app.post("/api/pause")
    def pause(request: Request) -> dict[str, object]:
        try:
            get_monitor(request).set_paused(True)
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return get_monitor(request).get_status()

    @app.post("/api/resume")
    def resume(request: Request) -> dict[str, object]:
        try:
            get_monitor(request).set_paused(False)
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return get_monitor(request).get_status()

    @app.put("/api/settings/capacity")
    def update_capacity(
        body: CapacitySettingsRequest,
        request: Request,
    ) -> dict[str, object]:
        if type(body.capacity_limit) is not int or body.capacity_limit <= 0:
            raise HTTPException(
                status_code=400,
                detail="Capacity limit must be a positive integer.",
            )
        try:
            active_monitor = get_monitor(request)
            active_monitor.set_capacity_limit(body.capacity_limit)
            return active_monitor.get_status()
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, ValueError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.get("/api/sessions")
    def sessions(request: Request, limit: int = 20) -> list[dict[str, object]]:
        if limit < 1 or limit > 100:
            raise HTTPException(status_code=400, detail="Limit must be between 1 and 100.")
        try:
            return [
                _session_response(summary)
                for summary in get_monitor(request).list_sessions(limit)
            ]
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.post("/api/sessions")
    def start_session(request: Request) -> dict[str, object]:
        try:
            session_id = get_monitor(request).start_session()
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, sqlite3.Error, ValueError) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return {"session_id": session_id, **get_monitor(request).get_status()}

    @app.post("/api/sessions/end")
    def end_session(request: Request) -> dict[str, object]:
        try:
            summary = get_monitor(request).end_session()
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, sqlite3.Error, ValueError) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return _session_response(summary)

    @app.get("/api/counting-line")
    def counting_line(request: Request) -> dict[str, object]:
        try:
            line = get_monitor(request).get_counting_line()
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return {"line": _counting_line_response(line)}

    @app.put("/api/counting-line")
    def save_counting_line(
        body: CountingLineRequest,
        request: Request,
    ) -> dict[str, object]:
        try:
            line = CountingLine(
                x1=body.x1,
                y1=body.y1,
                x2=body.x2,
                y2=body.y2,
                inside_sign=body.inside_sign,
            )
            get_monitor(request).set_counting_line(line)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return {"line": _counting_line_response(line)}

    @app.delete("/api/counting-line", status_code=204)
    def clear_counting_line(request: Request) -> None:
        try:
            get_monitor(request).set_counting_line(None)
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.get("/api/schedules")
    def schedules(request: Request) -> list[dict[str, object]]:
        try:
            active_monitor = get_monitor(request)
            return [
                {
                    **_schedule_response(schedule),
                    "has_sessions": active_monitor.schedule_has_sessions(
                        schedule.schedule_id
                    ),
                }
                for schedule in active_monitor.list_schedules()
                if schedule.schedule_id is not None
            ]
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.post("/api/schedules")
    def save_schedule(
        body: ScheduleRequest,
        request: Request,
    ) -> dict[str, object]:
        try:
            schedule = get_monitor(request).save_schedule(
                body.schedule_id,
                body.name,
                body.start_time,
                body.end_time,
                tuple(body.weekdays),
                body.enabled,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return _schedule_response(schedule)

    @app.delete("/api/schedules/{schedule_id}", status_code=204)
    def delete_schedule(schedule_id: int, request: Request) -> None:
        try:
            get_monitor(request).delete_schedule(schedule_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.get("/api/customers")
    def customers(query: str | None = None, limit: int = 200) -> list[dict[str, object]]:
        try:
            return [
                _loyalty_member_response(member)
                for member in loyalty_store.list_members(query, limit)
            ]
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.post("/api/customers", status_code=201)
    def create_customer(body: LoyaltyMemberRequest) -> dict[str, object]:
        try:
            member = loyalty_store.create_member(
                body.member_code,
                body.display_name,
                body.consent,
            )
        except DuplicateMemberCodeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return _loyalty_member_response(member)

    @app.put("/api/customers/{member_id}")
    def update_customer(
        member_id: int,
        body: LoyaltyMemberUpdateRequest,
    ) -> dict[str, object]:
        try:
            member = loyalty_store.update_display_name(member_id, body.display_name)
        except LoyaltyMemberNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return _loyalty_member_response(member)

    @app.post("/api/customers/{member_id}/visits", status_code=201)
    def record_customer_visit(member_id: int) -> dict[str, object]:
        try:
            return _loyalty_visit_response(loyalty_store.record_visit(member_id))
        except LoyaltyMemberNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.get("/api/customers/{member_id}/visits")
    def customer_visits(member_id: int, limit: int = 100) -> list[dict[str, object]]:
        try:
            return [
                _loyalty_visit_response(visit)
                for visit in loyalty_store.list_visits(member_id, limit)
            ]
        except LoyaltyMemberNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.delete("/api/customers/{member_id}", status_code=204)
    def delete_customer(member_id: int) -> None:
        try:
            loyalty_store.delete_member(member_id)
        except LoyaltyMemberNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error

    @app.get("/api/reports/sessions.csv")
    def export_sessions(request: Request) -> FileResponse:
        try:
            export_path = get_monitor(request).export_csv()
        except (OSError, sqlite3.Error, ValueError) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return FileResponse(
            export_path,
            media_type="text/csv",
            filename=export_path.name,
        )

    @app.get("/api/reports/summary")
    def report_summary(request: Request, days: int = 7) -> dict[str, object]:
        if days < 1 or days > 365:
            raise HTTPException(
                status_code=400,
                detail="Report days must be between 1 and 365.",
            )
        try:
            report = get_monitor(request).get_report(days)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except (OSError, sqlite3.Error) as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return _report_response(report)

    @app.get("/video.mjpg")
    def video(request: Request) -> StreamingResponse:
        active_monitor = get_monitor(request)

        def frames() -> Iterator[bytes]:
            last_frame_id = -1
            while True:
                frame_id, jpeg = active_monitor.get_latest_frame()
                if jpeg is not None and frame_id != last_frame_id:
                    last_frame_id = frame_id
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                if not active_monitor.get_status()["running"]:
                    break
                time.sleep(0.05)

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    return app
