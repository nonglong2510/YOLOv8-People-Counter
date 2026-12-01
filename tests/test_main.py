import contextlib
import io
import unittest
from unittest.mock import patch

from main import parse_args


class MainTests(unittest.TestCase):
    def test_web_dashboard_is_the_default_interface(self):
        with patch("sys.argv", ["main.py"]):
            args = parse_args()

        self.assertEqual(args.port, 8000)
        self.assertIsNone(args.camera_index)

    def test_web_interface_option_remains_supported(self):
        with patch("sys.argv", ["main.py", "--interface", "web"]):
            args = parse_args()

        self.assertEqual(args.interface, "web")

    def test_opencv_interface_option_is_rejected(self):
        stderr = io.StringIO()
        with patch("sys.argv", ["main.py", "--interface", "opencv"]):
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as error:
                    parse_args()

        self.assertEqual(error.exception.code, 2)
        self.assertIn("invalid choice", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
