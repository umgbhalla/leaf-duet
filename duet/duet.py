#!/usr/bin/env python3
"""Leaf API 1 renderer. Only this file is copied by Leaf."""

import bisect
import json
import re
import socket
import sys
import textwrap
import time
from pathlib import Path

HOME = Path.home() / ".local/share/leaf-duet"
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
LABEL = {
    "match": "Following",
    "near": "Approximate",
    "audio": "Audio only",
    "aside": "Moved passage",
}


def clock(t):
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def clip(text, width):
    return text if len(text) <= width else text[: max(0, width - 1)].rstrip() + "…"


def pair(left, right, width):
    return clip(left, max(1, width - len(right) - 2)).ljust(width - len(right)) + right


class Book:
    def __init__(self, data):
        self.data = data
        self.ps = data["paragraphs"]
        self.cues = data["cues"]
        self.ts = [c["t"] for c in self.cues]
        self.chapters = [s for s in data["sections"] if "t" in s]
        self.chapter_times = [s["t"] for s in self.chapters]
        self.duration = data["duration"]
        self.title = data["title"]
        self.last = []
        p = None
        for c in self.cues:
            if c["p"] is not None:
                p = c["p"]
            self.last.append(p)

    def index(self, t):
        return max(0, bisect.bisect_right(self.ts, t) - 1)

    def chapter(self, t):
        return bisect.bisect_right(self.chapter_times, t) - 1

    def context(self, p, word, width, count):
        # Keep the line containing the cue centre at a stable reading position.
        def wrap(i):
            return textwrap.wrap(self.ps[i]["text"], width - 4, break_on_hyphens=False)

        lines = wrap(p)
        target = 0
        for j, line in enumerate(lines):
            word -= len(TOKEN.findall(line))
            target = j
            if word < 0:
                break
        before = ["    " + s for s in lines[:target]]
        after = ["    " + s for s in lines[target + 1 :]]
        above = count // 2
        for i in range(p - 1, max(-1, p - count - 1), -1):
            if len(before) >= above or self.ps[i]["section"] != self.ps[p]["section"]:
                break
            before = ["    " + s for s in wrap(i)] + [""] + before
        for i in range(p + 1, min(len(self.ps), p + count + 1)):
            if len(after) >= count or self.ps[i]["section"] != self.ps[p]["section"]:
                break
            after += [""] + ["    " + s for s in wrap(i)]
        above = min(len(before), max(above, count - 1 - len(after)))
        page = (
            before[len(before) - above :]
            + ["  ┃ " + lines[target]]
            + after[: count - 1 - above]
        )
        return page + [""] * (count - len(page))

    def render(self, state, measure=74):
        width = max(26, min(measure, state.get("cols", 80) - 7))
        height = max(8, min(32, state.get("rows", 24) - 4))
        t = state["t"]
        idx = self.index(t)
        cue = self.cues[idx]
        p = state.get("browse")
        toc = state.get("toc")
        title = self.title.split(" (")[0]
        if toc is not None:
            n = min(height - 4, len(self.chapters))
            start = max(0, min(toc - n // 2, len(self.chapters) - n))
            lines = [
                pair("Contents", f"{toc + 1} / {len(self.chapters)}", width),
                "─" * width,
            ]
            for j, s in enumerate(self.chapters[start : start + n], start):
                mark = "  ┃ " if toc == j else "    "
                lines.append(pair(mark + s["name"], clock(s["t"]), width))
            lines += ["", "    Enter  listen here     Esc  back"]
            return "\n".join(clip(x, width) for x in lines)
        browsing = p is not None
        if not browsing:
            p = self.last[idx]
        if browsing:
            sub = self.ps[p].get("t")
            foot = (
                "Enter to listen at " + clock(sub)
                if sub is not None
                else "No linked audio for this paragraph"
            )
        if p is None:
            # Opening credits have no reliable printed location.
            lines = [
                pair("DUET", clock(t), width),
                "─" * width,
                "",
                *textwrap.wrap(title, width),
                "",
                "  Opening credits",
                "",
            ]
            upcoming = next((c for c in self.cues[idx:] if c["p"] is not None), None)
            if upcoming:
                lines += ["", clip("  Text begins at " + clock(upcoming["t"]), width)]
            while len(lines) > height and "" in lines:
                lines.remove("")
            return "\n".join(lines[:height])
        para = self.ps[p]
        heading = self.data["sections"][para["section"]]["name"]
        page = "p. " + para["page"] if para["page"] else "§ " + str(p + 1)
        if not browsing and cue["p"] is None:
            page = "Last match  ·  " + page
        head = [pair(heading, page, width), "─" * width]
        bottom = []
        if browsing:
            bottom = [clip(foot, width)]
        elif cue["p"] is None:
            bottom = ["Waiting for the next match"]
        count = max(1, height - len(head) - len(bottom) - 2)
        word = 0 if browsing else cue["word"]
        if word is None:
            word = next(
                (c["word"] for c in reversed(self.cues[:idx]) if c["p"] is not None), 0
            )
        body = self.context(p, word, width, count)
        return "\n".join(head + [""] + body + [""] + bottom)


def emit(**message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


def main():
    request = json.loads(sys.stdin.readline())
    if request["api"] != 1:
        raise ValueError("Duet needs Leaf extension API 1.")
    args = request["args"]
    width = request["settings"].get("width", 74)
    if not (HOME / "book.json").exists():
        raise ValueError("Build the local Duet index with align.py first.")
    book = Book(json.loads((HOME / "book.json").read_text()))
    if not args or args[0] == "--at":
        if not args:
            resume = HOME / "resume.json"
            t = json.loads(resume.read_text())["t"] if resume.exists() else 0
        elif len(args) == 2:
            t = float(args[1])
        else:
            raise ValueError("Use leaf duet --at SECONDS.")
        if not 0 <= t <= book.duration:
            raise ValueError("Time outside this recording.")
        emit(
            text=book.render({"t": t, "rows": 20})
            + "\n\n  Run leaf-duet for playback in Rex."
        )
        return
    if (
        len(args) != 2
        or args[0] != "--live"
        or not re.fullmatch("[a-f0-9]{12}", args[1])
    ):
        raise ValueError("Use leaf duet --at SECONDS or launch leaf-duet in Rex.")
    emit(text=book.title + "\n\nConnecting to the player…")
    with socket.socket(socket.AF_UNIX) as channel:
        for attempt in range(100):
            try:
                channel.connect(str(HOME / args[1] / "view"))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if attempt == 99:
                    raise ValueError("Player unavailable. Run leaf-duet again.")
                time.sleep(0.1)
        with channel.makefile("r", encoding="utf-8") as frames:
            for line in frames:
                state = json.loads(line)
                emit(text=book.render(state, width))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, IndexError) as e:
        emit(error=str(e))
