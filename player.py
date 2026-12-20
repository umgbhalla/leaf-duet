"""A small Rex transport. Leaf owns the independent reading pane."""

import bisect
import json
import os
import select
import shutil
import socket
import subprocess
import sys
import termios
import time
import tty
import zipfile
from pathlib import Path

from duet.duet import HOME, Book
from focus import paint
from waveform import cache_path


def save(path, data):
    tmp = path.with_suffix("." + str(os.getpid()))
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


class Player:
    def __init__(self, recording, start, muted):
        self.conn, child = socket.socketpair()
        self.conn.settimeout(3)
        self.lines = self.conn.makefile("rb")
        with child:
            fd = child.fileno()
            self.proc = subprocess.Popen(
                [
                    shutil.which("mpv") or "/opt/homebrew/bin/mpv",
                    "--no-config",
                    "--no-video",
                    "--pause",
                    "--keep-open=yes",
                    "--really-quiet",
                    "--no-terminal",
                    "--audio-display=no",
                    f"--start={start}",
                    f"--input-ipc-client=fd://{fd}",
                    "--mute=yes" if muted else "--mute=no",
                    "--",
                    recording,
                ],
                pass_fds=[fd],
            )
        for _ in range(100):
            if self.get("time-pos") is not None:
                break
            time.sleep(0.03)
        else:
            self.close()
            raise RuntimeError("mpv could not load the indexed recording.")

    def call(self, *cmd):
        self.conn.sendall(
            (json.dumps({"command": cmd, "request_id": 1}) + "\n").encode()
        )
        for line in self.lines:
            reply = json.loads(line)
            if reply.get("request_id") == 1:
                if reply["error"] not in ("success", "property unavailable"):
                    raise RuntimeError(reply["error"])
                return reply.get("data")
        raise RuntimeError("mpv stopped.")

    def get(self, name):
        return self.call("get_property", name)

    def close(self):
        self.lines.close()
        self.conn.close()
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=2)


class Transport:
    def __init__(self, book, mpv, t):
        self.book, self.mpv = book, mpv
        self.state = {
            "t": t,
            "browse": None,
            "toc": None,
            "captions": True,
            "detail": False,
        }
        self.peaks = b""
        self.help = False
        self.bionic = "light"
        self.speed = 1.0
        self.prompt = None
        self.note = ""
        self.paused = True

    def follow(self):
        self.state.update(browse=None, toc=None)
        self.note = ""

    def seek(self, t):
        t = max(0, min(self.book.duration - 0.1, t))
        self.mpv.call("seek", t, "absolute+exact")
        self.state["t"] = t
        self.follow()

    def key(self, key):
        s = self.state
        book = self.book
        t = s["t"]
        if self.prompt is not None:
            if key == "\x1b":
                self.prompt = None
            elif key == "\x7f":
                self.prompt = self.prompt[:-1]
            elif key == "\r":
                try:
                    parts = self.prompt.split(":")
                    if not 1 <= len(parts) <= 3:
                        raise ValueError
                    seconds = sum(int(v) * 60**i for i, v in enumerate(reversed(parts)))
                    if not 0 <= seconds < book.duration:
                        raise ValueError
                    self.seek(seconds)
                except ValueError:
                    self.note = "Outside recording"
                self.prompt = None
            elif key in "0123456789:" and len(self.prompt) < 10:
                self.prompt += key
            return
        self.note = ""
        if key == "?":
            self.help = not self.help
        elif key == "\x1b" or key == "f":
            self.help = False
            self.follow()
        elif key == " ":
            self.mpv.call("cycle", "pause")
        elif key == "g":
            self.seek(0)
        elif key == ":":
            self.prompt = ""
        elif key in ("h", "l", "H", "L"):
            self.seek(t + {"h": -5, "l": 5, "H": -30, "L": 30}[key])
        elif key in ("[", "]"):
            times = book.chapter_times
            i = (
                bisect.bisect_left(times, t - 1) - 1
                if key == "["
                else bisect.bisect_right(times, t + 0.1)
            )
            if i < len(times):
                self.seek(times[i] if i >= 0 else 0)
            else:
                self.note = "Last section"
        elif key in ("-", "+", "="):
            self.speed = (
                1.0
                if key == "="
                else min(2.5, max(0.5, self.speed + (0.1 if key == "+" else -0.1)))
            )
            self.mpv.call("set_property", "speed", round(self.speed, 2))
        elif key == "b":
            self.bionic = {"light": "strong", "strong": "off", "off": "light"}[
                self.bionic
            ]
        elif key == "v":
            self.open_figure()
        elif key == "c":
            s["captions"] = not s["captions"]
        elif key == "i":
            s["detail"] = not s["detail"]
        elif key == "t":
            if s["toc"] is None:
                s.update(toc=max(0, book.chapter(t)), browse=None)
            else:
                self.follow()
        elif key in ("j", "k"):
            change = 1 if key == "j" else -1
            if s["toc"] is not None:
                s["toc"] = min(len(book.chapters) - 1, max(0, s["toc"] + change))
            else:
                pos = (
                    s["browse"] if s["browse"] is not None else book.last[book.index(t)]
                )
                s["browse"] = min(len(book.ps) - 1, max(0, (pos or 0) + change))
        elif key == "\r":
            if s["toc"] is not None:
                self.seek(book.chapter_times[s["toc"]])
            elif s["browse"] is not None:
                p = book.ps[s["browse"]]
                if "t" in p:
                    self.seek(p["t"])
                else:
                    self.note = "No linked audio"
        elif key == "d":
            # Skip directly to the next change in reading order.
            i = book.index(t)
            for j in range(i + 1, len(book.cues)):
                if (
                    book.cues[j]["kind"] == "aside"
                    and book.cues[j - 1]["kind"] != "aside"
                ):
                    self.seek(book.ts[j])
                    break
            else:
                self.note = "No later moved passage"

    def figure(self):
        current = self.state["browse"]
        if current is None:
            current = self.book.last[self.book.index(self.state["t"])]
        if current is None:
            return None
        for delta in (0, 1, -1, 2, -2, 3, -3):
            i = current + delta
            if 0 <= i < len(self.book.ps):
                p = self.book.ps[i]
                if "figure" in p and p["section"] == self.book.ps[current]["section"]:
                    return p
        return None

    def open_figure(self):
        fig = self.figure()
        if fig is None:
            self.note = "No nearby figure"
            return
        with zipfile.ZipFile(self.book.data["epub"]) as archive:
            image = archive.read(fig["figure"])
        path = HOME / Path(fig["figure"]).name
        if path.suffix.lower() not in (".jpg", ".png", ".jpeg"):
            return
        path.write_bytes(image)
        subprocess.run(
            [
                "rex",
                "window",
                "new",
                "-s",
                self.session,
                fig["text"].split(". ", 1)[0],
                "--",
                str(Path.home() / ".local/bin/leaf"),
                "open",
                str(path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )


def run(folder, session, block, start, muted):
    book = Book(json.loads((HOME / "book.json").read_text()))
    path = folder / "view"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen(1)
        server.settimeout(12)
        channel, _ = server.accept()
    with channel:
        mpv = Player(book.data["audio"], start, muted)
        ui = Transport(book, mpv, start)
        peaks = cache_path(book.data["audio"])
        if peaks.exists():
            ui.peaks = peaks.read_bytes()
        ui.session = session
        config = HOME / "settings.json"
        prefs = json.loads((folder / "prefs.json").read_text())
        ui.bionic = prefs.get("bionic", "light")
        ui.state.update(
            captions=prefs.get("captions", True), detail=prefs.get("detail", False)
        )
        ui.speed = prefs.get("speed", 1.0)
        mpv.call("set_property", "speed", ui.speed)
        old = termios.tcgetattr(0)
        saved = sent = painted = None
        # The launcher sends changes to this specific live player. Keep Rex
        # keystrokes separate so a command cannot be typed into a time prompt.
        for _ in range(100):
            if (folder / "control").exists():
                break
            time.sleep(0.03)
        target = (folder / "control").read_text()

        def apply_options(options):
            if "layout" in options:
                side = options["layout"] == "side"
                subprocess.run(
                    [
                        "rex",
                        "move",
                        "-s",
                        session,
                        target,
                        "right" if side else "below",
                        block,
                        "--ratio",
                        "36" if side else "39",
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                prefs["layout"] = options["layout"]
            if "bionic" in options:
                ui.bionic = prefs["bionic"] = options["bionic"]
            if "at" in options:
                ui.seek(options["at"])
                ui.prompt = None
            if not muted:
                save(config, prefs)

        (folder / "ready").touch()
        try:
            tty.setcbreak(0)
            print("\033[?1049h\033[?25l", end="", flush=True)
            while True:
                change = folder / "change.json"
                if change.exists():
                    apply_options(json.loads(change.read_text()))
                    change.unlink()
                s = ui.state
                t = mpv.get("time-pos")
                if t is not None:
                    s["t"] = min(book.duration, max(0, t))
                ui.paused = mpv.get("pause")
                cols, rows = os.get_terminal_size()
                size = folder / "size"
                if size.exists():
                    s["cols"], s["rows"] = json.loads(size.read_text())
                else:
                    s.update(cols=cols, rows=18)
                frame = json.dumps({**s, "t": round(s["t"], 2)}) + "\n"
                if frame != sent:
                    channel.sendall(frame.encode())
                    sent = frame
                display = paint(ui, cols, rows)
                if painted != display:
                    print(display, end="", flush=True)
                    painted = display
                tick = int(s["t"] / 5)
                if not muted and saved != tick:
                    save(
                        HOME / "resume.json", {"t": s["t"], "audio": book.data["audio"]}
                    )
                    saved = tick
                ready, _, _ = select.select(
                    [0, channel], [], [], 0.18 if not ui.paused else 0.45
                )
                if channel in ready:
                    break
                if 0 in ready:
                    raw = os.read(0, 64)
                    if not raw:
                        break
                    keys = raw.decode("ascii", "ignore").replace("\n", "\r")
                    for arrow, key in zip("ABCD", "kjlh"):
                        keys = keys.replace("\x1b[" + arrow, key)
                    if "q" in keys:
                        break
                    for key in keys:
                        if key == "m" and ui.prompt is None:
                            apply_options(
                                {
                                    "layout": "stacked"
                                    if prefs["layout"] == "side"
                                    else "side"
                                }
                            )
                        else:
                            ui.key(key)
                    if not muted and any(key in "bci+-=" for key in keys):
                        prefs.update(
                            bionic=ui.bionic,
                            captions=s["captions"],
                            detail=s["detail"],
                            speed=round(ui.speed, 1),
                        )
                        save(config, prefs)
        finally:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
            print("\033[0m\033[?25h\033[?1049l", end="", flush=True)
            mpv.close()
            if not muted:
                save(
                    HOME / "resume.json",
                    {"t": ui.state["t"], "audio": book.data["audio"]},
                )
            subprocess.run(
                ["rex", "send-key", "-s", session, "-b", block, "q"],
                stderr=subprocess.DEVNULL,
                check=False,
            )


if __name__ == "__main__":
    folder = HOME / sys.argv[1]
    try:
        run(folder, sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5] == "1")
    except (KeyboardInterrupt, BrokenPipeError, ConnectionResetError):
        pass
    finally:
        for name in ("view", "ready", "prefs.json", "control", "change.json"):
            (folder / name).unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            pass
