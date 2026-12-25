"""Which port an app takes when its own is busy. The same file sits in every wallet finder."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import finder  # noqa: E402


class PortTest(unittest.TestCase):
    def pick(self, port, busy):
        with mock.patch.object(finder, "_port_free", lambda p: p not in busy), mock.patch.object(finder, "_ours_on", lambda p: []), \
                mock.patch.object(finder, "_holder", lambda p: ""), mock.patch("builtins.print"):
            return finder._free_port(port)

    def test_never_takes_another_finders_port(self):
        self.assertEqual(self.pick(8502, set()), 8502)
        self.assertEqual(self.pick(8501, {8501}), 8505)
        self.assertEqual(self.pick(8502, {8502}), 8505)
        self.assertEqual(self.pick(8503, {8503, 8505}), 8506)

    def test_other_ports_just_move_on(self):
        self.assertEqual(self.pick(8600, {8600}), 8601)


if __name__ == "__main__":
    unittest.main()
