import unittest
from unittest.mock import patch

from ai_human_detected.detector import PersonDetector


class FakeResult:
    def __init__(self, boxes, plotted_frame="annotated"):
        self.boxes = boxes
        self.plotted_frame = plotted_frame

    def plot(self, **kwargs):
        self.plot_kwargs = kwargs
        return self.plotted_frame


class FakeBoxes:
    def __init__(self, track_ids, coordinates):
        self.id = FakeTensor(track_ids)
        self.xyxy = FakeTensor(coordinates)

    def __len__(self):
        return len(self.id.values)


class FakeTensor:
    def __init__(self, values):
        self.values = values

    def tolist(self):
        return self.values


class FakeModel:
    def __init__(self, result):
        self.result = result
        self.predict_args = None
        self.track_args = None

    def predict(self, **kwargs):
        self.predict_args = kwargs
        return [self.result]

    def track(self, **kwargs):
        self.track_args = kwargs
        return [self.result]


class PersonDetectorTests(unittest.TestCase):
    @patch("ai_human_detected.detector.cv2.putText", side_effect=lambda frame, *args: frame)
    def test_counts_only_the_person_detections_returned_by_model(self, _put_text):
        model = FakeModel(FakeResult(boxes=[object(), object()]))
        detector = PersonDetector(model=model)

        frame, count = detector.process_frame("source-frame")

        self.assertEqual(frame, "annotated")
        self.assertEqual(count, 2)
        self.assertEqual(model.predict_args["source"], "source-frame")
        self.assertEqual(model.predict_args["classes"], [0])

    @patch("ai_human_detected.detector.cv2.putText", side_effect=lambda frame, *args: frame)
    def test_returns_zero_when_model_has_no_boxes(self, _put_text):
        detector = PersonDetector(model=FakeModel(FakeResult(boxes=None)))

        _frame, count = detector.process_frame("source-frame")

        self.assertEqual(count, 0)

    @patch("ai_human_detected.detector.cv2.putText", side_effect=lambda frame, *args: frame)
    def test_tracking_frame_returns_temporary_ids_and_enables_persistent_tracking(
        self,
        put_text,
    ):
        boxes = FakeBoxes(track_ids=[17, 23], coordinates=[[1, 2, 10, 20], [3, 4, 12, 24]])
        model = FakeModel(FakeResult(boxes=boxes))
        detector = PersonDetector(model=model)

        frame, count, track_ids = detector.process_tracking_frame("source-frame")

        self.assertEqual(frame, "annotated")
        self.assertEqual(count, 2)
        self.assertEqual(track_ids, {17: (5.5, 20.0), 23: (7.5, 24.0)})
        self.assertTrue(model.track_args["persist"])
        self.assertEqual(model.track_args["classes"], [0])
        labels = [call.args[1] for call in put_text.call_args_list]
        self.assertIn("ID: 17", labels)
        self.assertIn("ID: 23", labels)

    def test_rejects_confidence_outside_range(self):
        with self.assertRaises(ValueError):
            PersonDetector(confidence=1.1, model=FakeModel(FakeResult(boxes=[])))


if __name__ == "__main__":
    unittest.main()
