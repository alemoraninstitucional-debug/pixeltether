"""The main loop draws only what changed (ui/render.py FrameCanvas, ui/runner.py Pace)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ui.render import FrameCanvas          # noqa: E402
from ui.runner import Pace                 # noqa: E402


class Out(object):
    w, h = 640, 480

    def __init__(self):
        self.calls = []

    def clear(self, *a):
        self.calls.append(("clear",) + a)

    def rect(self, *a):
        self.calls.append(("rect",) + a)

    def text(self, *a):
        self.calls.append(("text",) + a)

    def present(self):
        self.calls.append(("present",))


def frame(c, word):
    c.clear((0, 0, 0))
    c.rect(1, 2, 3, 4, (5, 6, 7))
    c.text(8, 9, word, (1, 1, 1), 2)


class TestFrames(unittest.TestCase):
    def test_same_frame_is_drawn_once(self):
        o = Out()
        c = FrameCanvas(o)
        frame(c, "a")
        self.assertTrue(c.present())
        want = [("clear", (0, 0, 0)), ("rect", 1, 2, 3, 4, (5, 6, 7)), ("text", 8, 9, "a", (1, 1, 1), 2), ("present",)]
        self.assertEqual(o.calls, want)
        frame(c, "a")
        self.assertFalse(c.present())
        self.assertEqual(o.calls, want)
        frame(c, "a")
        self.assertFalse(c.present(force=True))
        self.assertEqual(o.calls, want * 2)
        frame(c, "b")
        self.assertTrue(c.present())
        self.assertEqual(len(o.calls), 12)
        self.assertEqual((c.w, c.h), (640, 480))

    def test_pace(self):
        p = Pace()
        seen = []
        for _ in range(100):
            d = p.due(False)
            seen.append(d)
            if d:
                p.drawn(False)
        self.assertEqual(seen[:4], [True] * 4)
        self.assertEqual(sum(seen[60:100]), 10)
        self.assertTrue(p.due(True))            # a button: at once
        p.drawn(True)
        self.assertTrue(p.due(False))           # and what it set moving, every turn


if __name__ == "__main__":
    unittest.main()
