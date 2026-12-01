from typing import Any

import cv2
from ultralytics import YOLO


class PersonDetector:
    def __init__(
        self,
        model_path: str = "yolov8n.pt",
        confidence: float = 0.25,
        image_size: int = 640,
        model: Any = None,
    ) -> None:
        if not 0 <= confidence <= 1:
            raise ValueError("Confidence must be between 0 and 1.")
        if image_size <= 0:
            raise ValueError("Image size must be greater than zero.")

        self.model_path = model_path
        self.model = model if model is not None else YOLO(model_path)
        self.confidence = confidence
        self.image_size = image_size

    def process_frame(self, frame: Any) -> tuple[Any, int]:
        results = self.model.predict(
            source=frame,
            classes=[0],
            conf=self.confidence,
            imgsz=self.image_size,
            verbose=False,
        )
        result = results[0]
        count = len(result.boxes) if result.boxes is not None else 0
        annotated_frame = result.plot()
        cv2.putText(
            annotated_frame,
            f"People: {count}",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 255, 0),
            2,
            cv2.LINE_AA,
        )
        return annotated_frame, count

    def process_tracking_frame(
        self,
        frame: Any,
    ) -> tuple[Any, int, dict[int, tuple[float, float]]]:
        results = self.model.track(
            source=frame,
            classes=[0],
            conf=self.confidence,
            imgsz=self.image_size,
            persist=True,
            verbose=False,
        )
        result = results[0]
        boxes = result.boxes
        count = len(boxes) if boxes is not None else 0
        tracked_people: dict[int, tuple[float, float]] = {}
        annotated_frame = result.plot(labels=False)

        if boxes is not None and boxes.id is not None:
            track_ids = [int(track_id) for track_id in boxes.id.tolist()]
            for coordinates, track_id in zip(boxes.xyxy.tolist(), track_ids):
                x1, y1 = int(coordinates[0]), max(15, int(coordinates[1]) - 8)
                center_x = (float(coordinates[0]) + float(coordinates[2])) / 2
                foot_y = float(coordinates[3])
                tracked_people[track_id] = (center_x, foot_y)
                cv2.putText(
                    annotated_frame,
                    f"ID: {track_id}",
                    (x1, y1),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )

        cv2.putText(
            annotated_frame,
            f"People: {count}",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 255, 0),
            2,
            cv2.LINE_AA,
        )
        return annotated_frame, count, tracked_people

