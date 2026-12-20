import json
import re
import unittest
from itertools import pairwise
from unittest.mock import Mock

from align import align, words
from duet.duet import HOME, Book
from focus import BOLD, HIT, MOVED, emphasis, paint
from player import Transport


class Alignment(unittest.TestCase):
    def test_reordered_sidebar_and_unspoken_text(self):
        paragraphs = [
            "A bright yellow boat is tied beside the pier.",
            "Keep an eye on the wind direction.",
            "Before we leave the harbour we will inspect all our sails and carefully check every knot.",
            "Image credit and publication information for the printed edition.",
            "The last thing to do is check the compass against the chart.",
        ]
        cues = [
            {"text": x}
            for x in [
                "Presented by a different publisher.",
                paragraphs[0],
                paragraphs[2],
                paragraphs[1],
                paragraphs[4],
                "Thanks for listening today.",
            ]
        ]
        align([{"text": p} for p in paragraphs], cues)
        self.assertEqual([c["p"] for c in cues], [None, 0, 2, 1, 4, None])
        self.assertEqual(cues[3]["kind"], "aside")

    def test_no_shared_text(self):
        cues = [{"text": "An unrelated track runs across the valley."}]
        align([{"text": "Bright birds fly over a sunlit city."}], cues)
        self.assertIsNone(cues[0]["p"])

    def test_emphasis(self):
        self.assertEqual(emphasis("sampling", "off"), "sampling")
        self.assertEqual(emphasis("the", "light"), "the")
        self.assertTrue(emphasis("sampling", "light").startswith(BOLD + "sam"))
        self.assertTrue(emphasis("sampling", "strong").startswith(BOLD + "samp"))


@unittest.skipUnless((HOME / "book.json").exists(), "Local book is not indexed")
class InstalledBook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = Book(json.loads((HOME / "book.json").read_text()))
        if "Thinking in Systems" not in cls.book.title:
            raise unittest.SkipTest("Other title")

    def test_all_positions(self):
        b = self.book
        self.assertTrue(all(a["end"] <= c["t"] + 0.001 for a, c in pairwise(b.cues)))
        self.assertGreater(b.cues[-1]["end"], b.duration - 2)
        fixed = [c["p"] for c in b.cues if c["kind"] == "match"]
        self.assertEqual(sorted(fixed), fixed)
        self.assertGreater(len(fixed), 7500)
        self.assertEqual(len([s for s in b.chapters if "chapter" in s["src"]]), 7)
        for i, c in enumerate(b.cues):
            self.assertEqual(b.index(c["t"]), i)
            if c["p"] is None:
                self.assertEqual(c["kind"], "audio")
                continue
            printed = words(b.ps[c["p"]]["text"])
            self.assertLess(c["word"], len(printed))
            for m in c.get("marks", []):
                self.assertIn(printed[m], words(c["text"]))

    def test_real_drift(self):
        b = self.book
        self.assertEqual(b.cues[b.index(0)]["kind"], "audio")
        self.assertEqual(b.cues[b.index(1829)]["kind"], "aside")
        self.assertEqual(b.cues[b.index(1871)]["kind"], "match")
        self.assertEqual(b.cues[b.index(23184)]["kind"], "audio")
        ui = Transport(b, Mock(), 1829)
        self.assertIn(MOVED, paint(ui, 90, 32))
        ui.key("f")
        ui.seek(31)
        self.assertIn(HIT, paint(ui, 90, 32))
        ui.key("t")
        ui.key("j")
        ui.key("\r")
        self.assertEqual(ui.state["t"], 201)
        ui.seek(2610)
        self.assertIn("Figure 1.", ui.figure()["text"])

    def test_panes_have_separate_content(self):
        b = self.book
        ui = Transport(b, Mock(), 31)
        ui.peaks = bytes(range(100)) * 8
        cue = b.cues[b.index(31)]["text"]
        page = b.render(ui.state)
        audio = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", paint(ui, 80, 38))
        self.assertEqual(audio.count(cue), 1)
        self.assertNotIn(cue, page)
        self.assertIn("systems modeling and teaching", page)
        self.assertNotIn("systems modeling and teaching", audio)
        self.assertIn("NEXT SECTION", audio)
        ui.key("c")
        self.assertNotIn("distilled", paint(ui, 80, 38))
        self.assertEqual(b.render(ui.state), page)

    def test_layout(self):
        b = self.book
        for cols, rows in [(40, 14), (74, 24), (120, 40)]:
            for t in [0, 31, 1829, 1871, 2610, 23184]:
                ui = Transport(b, Mock(), t)
                ui.state.update(cols=cols, rows=rows)
                leaf = b.render(ui.state)
                self.assertNotIn("\x1b", leaf)
                self.assertLessEqual(max(map(len, leaf.splitlines())), cols - 6)
                self.assertLessEqual(len(leaf.splitlines()), rows - 4)
                focus = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", paint(ui, cols, rows))
                self.assertLessEqual(max(map(len, focus.splitlines())), cols)
                self.assertLessEqual(len(focus.splitlines()), rows)
