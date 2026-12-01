import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from screenshot_tool import xdisplay
from screenshot_tool.xdisplay import parse_display, x11_display_reachable


class ParseDisplayTests(unittest.TestCase):
    def test_local_display_shapes(self):
        self.assertEqual(parse_display(":0"), ("", 0))
        self.assertEqual(parse_display(":1.0"), ("", 1))
        self.assertEqual(parse_display("unix:2"), ("", 2))

    def test_remote_display_keeps_host_and_number(self):
        self.assertEqual(parse_display("host:10.0"), ("host", 10))
        self.assertEqual(parse_display("localhost:10"), ("localhost", 10))

    def test_explicit_socket_path(self):
        self.assertEqual(parse_display("/tmp/.X11-unix/X3"), ("", 3))

    def test_malformed_values_are_rejected(self):
        for value in ("", "   ", "garbage", ":abc", ":/tmp/.X11-unix/Xfoo", "host:"):
            with self.subTest(value=value):
                self.assertIsNone(parse_display(value))


class ReachableTests(unittest.TestCase):
    def test_abstract_socket_is_tried_first(self):
        attempts = []

        def connect(address):
            attempts.append(address)
            if not address.startswith("\0"):
                raise OSError("no filesystem socket")

        self.assertTrue(x11_display_reachable(":0", connect_unix=connect))
        self.assertEqual(attempts, ["\0/tmp/.X11-unix/X0"])

    def test_filesystem_socket_is_the_fallback(self):
        attempts = []

        def connect(address):
            attempts.append(address)
            if address.startswith("\0"):
                raise OSError("abstract socket missing")

        self.assertTrue(x11_display_reachable(":7", connect_unix=connect))
        self.assertEqual(attempts, ["\0/tmp/.X11-unix/X7", "/tmp/.X11-unix/X7"])

    def test_dead_display_reports_false_after_both_attempts(self):
        attempts = []

        def connect(address):
            attempts.append(address)
            raise ConnectionRefusedError("nobody home")

        self.assertFalse(x11_display_reachable(":0", connect_unix=connect))
        self.assertEqual(len(attempts), 2)

    def test_remote_display_uses_the_tcp_port(self):
        calls = []
        self.assertTrue(
            x11_display_reachable("host:10.0", connect_tcp=lambda h, p: calls.append((h, p)))
        )
        self.assertEqual(calls, [("host", 6010)])

    def test_unreachable_tcp_host_reports_false(self):
        def refuse(_host, _port):
            raise OSError("connection refused")

        self.assertFalse(x11_display_reachable("host:10.0", connect_tcp=refuse))

    def test_unparsable_display_is_not_reachable(self):
        self.assertFalse(x11_display_reachable("garbage"))

    def test_real_listening_socket_is_detected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "X9"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(path))
                server.listen(1)
                with mock.patch.object(xdisplay, "X11_SOCKET_DIR", Path(temp_dir)):
                    self.assertTrue(x11_display_reachable(":9"))
            with mock.patch.object(xdisplay, "X11_SOCKET_DIR", Path(temp_dir)):
                self.assertFalse(x11_display_reachable(":9"))


if __name__ == "__main__":
    unittest.main()
