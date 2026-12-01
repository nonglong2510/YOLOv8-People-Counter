import argparse
from dataclasses import replace

from ai_human_detected.detector import PersonDetector
from ai_human_detected.settings import load_settings, validate_settings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the local restaurant people-counting web dashboard."
    )
    parser.add_argument(
        "--camera-index",
        type=int,
        default=None,
        help="Index of the webcam device (overrides the saved setting).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Ultralytics model weights (overrides the saved setting).",
    )
    parser.add_argument(
        "--confidence",
        type=float,
        default=None,
        help="Minimum detection confidence from 0 to 1 (overrides the saved setting).",
    )
    parser.add_argument(
        "--image-size",
        type=int,
        default=None,
        help="Inference image size (overrides the saved setting).",
    )
    parser.add_argument(
        "--capacity-limit",
        type=int,
        default=None,
        help="Maximum room capacity (overrides the saved setting).",
    )
    parser.add_argument(
        "--interface",
        choices=("web",),
        default="web",
        help="Web dashboard (the only supported interface).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Local port for the web dashboard.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = load_settings()
    settings = replace(
        settings,
        camera_index=args.camera_index if args.camera_index is not None else settings.camera_index,
        model_path=args.model if args.model is not None else settings.model_path,
        confidence=args.confidence if args.confidence is not None else settings.confidence,
        image_size=args.image_size if args.image_size is not None else settings.image_size,
        capacity_limit=(
            args.capacity_limit
            if args.capacity_limit is not None
            else settings.capacity_limit
        ),
    )
    settings = validate_settings(settings)
    detector = PersonDetector(
        model_path=settings.model_path,
        confidence=settings.confidence,
        image_size=settings.image_size,
    )
    import uvicorn

    from ai_human_detected.web_app import create_web_app

    print(f"Open the restaurant dashboard at http://127.0.0.1:{args.port}")
    uvicorn.run(
        create_web_app(
            detector,
            camera_index=settings.camera_index,
            capacity_limit=settings.capacity_limit,
        ),
        host="127.0.0.1",
        port=args.port,
    )


if __name__ == "__main__":
    main()
