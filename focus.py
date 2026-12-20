"""ANSI focus pane. Leaf itself receives plain API 1 snapshots only."""

import textwrap

from duet.duet import LABEL, TOKEN, clip, clock, pair

RESET = "\033[0m"
INK = "\033[38;2;213;220;231m"
DIM = "\033[38;2;154;166;185m"
MINT = "\033[38;2;134;226;199m"
AMBER = "\033[38;2;243;196;122m"
HIT = "\033[48;2;40;94;85m\033[38;2;242;255;247m"
MOVED = "\033[48;2;106;75;34m\033[38;2;255;244;218m"
BOLD = "\033[1m"
PLAIN = "\033[22m"


def emphasis(word, strength):
    if strength == "off" or len(word) < (4 if strength == "light" else 2):
        return word
    n = min(4, (len(word) + 2) // 3) if strength == "light" else (len(word) + 1) // 2
    return BOLD + word[:n] + PLAIN + word[n:]


def waveform(peaks, t, width):
    """A moving five-samples-per-column window, centred on the playhead."""
    centre = width // 2
    current = int(t * 10)
    chars = "·▁▂▃▄▅▆▇█"
    result = []
    for col in range(width):
        i = current + (col - centre) * 5
        if col == centre:
            result.append(INK + "┃" + DIM)
        elif i < 0 or i >= len(peaks):
            result.append(" ")
        else:
            peak = max(peaks[i : i + 5])
            result.append(chars[min(8, round((peak / 110) ** 0.7 * 8))])
    return MINT + "".join(result) + RESET


def narration(book, cue, width, strength):
    """Style the spoken cue once. The full printed passage stays in Leaf."""
    marked = set()
    if cue["p"] is not None:
        printed = TOKEN.findall(book.ps[cue["p"]]["text"])
        marked = [printed[i].casefold().replace("’", "'") for i in cue.get("marks", [])]
    color = HIT if cue["kind"] == "match" else MOVED

    def style(match):
        word = match[0]
        key = word.casefold().replace("’", "'")
        value = emphasis(word, strength)
        if key in marked:
            marked.remove(key)
            return color + value + RESET + INK
        return AMBER + value + INK if cue["p"] is not None else value

    lines = textwrap.wrap(cue["text"], width, break_on_hyphens=False)
    return [
        INK + TOKEN.sub(style, line).replace(RESET + INK + " " + color, " ") + RESET
        for line in lines
    ]


def paint(ui, cols, rows):
    book, s = ui.book, ui.state
    t = s["t"]
    cue = book.cues[book.index(t)]
    width = min(59, max(20, cols - 6))
    pad = " " * max(0, (cols - width) // 2)
    idx = book.chapter(t)
    label = LABEL[cue["kind"]]
    silent = t < cue["t"] or t > cue["end"] + 0.35
    if silent:
        label = "Pause in narration"
    tone = MINT if cue["kind"] == "match" else AMBER
    status = "PAUSED" if ui.paused else "PLAYING"
    position = clock(t) + " / " + clock(book.duration)
    right = f"{ui.speed:.1f}×"
    meter = max(4, width - len(position) - len(right) - 4)
    pos = min(meter - 1, int(meter * t / book.duration))
    bar = ["─"] * meter
    for start in book.chapter_times:
        bar[min(meter - 1, int(start / book.duration * meter))] = "┊"
    bar[:pos] = ["━"] * pos
    bar[pos] = "●"
    progress = (
        INK
        + position
        + "  "
        + MINT
        + "".join(bar[: pos + 1])
        + DIM
        + "".join(bar[pos + 1 :])
        + "  "
        + INK
        + right
    )
    title = MINT + BOLD + pair("AUDIO", status, width) + RESET
    head = [title]
    if ui.peaks and rows >= 16 and not ui.help:
        head += ["", waveform(ui.peaks, t, width)]
    meta = (
        pair(label, "Bionic " + ui.bionic, width)
        if width >= 33 and s["captions"]
        else label
    )
    body = [tone + meta, ""]
    if not silent and (s["captions"] or cue["kind"] == "audio"):
        body += narration(book, cue, width, ui.bionic)
    elif silent:
        body.append(DIM + "…")
    else:
        body.append(DIM + "c  Show captions")
    if s["detail"] and not silent:
        body += ["", DIM + clip(f"{cue['shared']} of {cue['n']} words aligned", width)]
    if rows >= 23:
        end = (
            book.chapter_times[idx + 1]
            if idx + 1 < len(book.chapters)
            else book.duration
        )
        next_name = (
            book.chapters[idx + 1]["name"]
            if idx + 1 < len(book.chapters)
            else "End of recording"
        )
        body += [
            "",
            DIM + "─" * width,
            "",
            MINT
            + pair(
                "NEXT SECTION" if idx + 1 < len(book.chapters) else "REMAINING",
                clock(max(0, end - t)) + " left",
                width,
            ),
            INK
            + clip(("]  " if idx + 1 < len(book.chapters) else "") + next_name, width),
        ]
    if rows >= 32:
        body += [
            "",
            DIM + clip("←/→  Seek 5s     [/]  Section     :  Go to time", width),
            DIM + clip("d  Moved passage     m  Layout     c  Captions", width),
        ]
    if ui.help:
        body = [
            MINT + "Playback",
            "",
            INK + "Space    Play or pause",
            "h l      Seek 5 seconds",
            "H L      Seek 30 seconds",
            "[ ]      Previous or next section",
            ":        Go to time     g   Start",
            "- + =    Speed down, up or reset",
            "",
            MINT + "Reading",
            "",
            INK + "t        Contents",
            "j k      Browse paragraphs",
            "Enter    Jump to selection",
            "f        Follow narration",
            "b        Cycle word emphasis",
            "c        Toggle captions",
            "i        Show match evidence",
            "d        Next moved passage",
            "v        Open nearby figure",
            "m        Switch pane layout",
            "?        Close help     q   Quit",
        ]
        if rows < 29:
            body = [
                x for x in body if x and x not in (MINT + "Playback", MINT + "Reading")
            ]
    if ui.prompt is not None:
        hint = "Go to  " + ui.prompt + "▏    Enter  jump    Esc  back"
    elif ui.note:
        hint = ui.note
    elif ui.help:
        hint = "?  Close help"
    elif s["browse"] is not None or s["toc"] is not None:
        hint = "j/k  move   Enter  jump   f  follow"
    else:
        hint = "Space  play/pause   t  contents   b  style   ?  help"
    if width < 51 and not ui.note and ui.prompt is None and not ui.help:
        hint = "Space  play   b  style   ?  keys"
    footer = [progress, "", DIM + clip(hint, width)]
    fig = ui.figure()
    if fig is not None and rows >= 24 and not ui.help:
        footer.insert(
            0,
            AMBER
            + clip(
                "v  "
                + fig["text"].split(". ", 1)[0]
                + "   "
                + fig["text"].partition(". ")[2],
                width,
            ),
        )
        footer.insert(1, "")
    if rows < 17:
        head = [title]
    if rows < 12:
        footer = [progress, DIM + clip(hint, width)]
    if ui.help and rows < 24:
        body = [
            INK + x
            for x in [
                "h/l  5s   H/L  30s   g  start",
                "[ ]  section   :  time   t  contents",
                "j/k  browse    Enter  jump   f  follow",
                "b  bold   c  captions   i  evidence",
                "d moved  v figure  m layout  +/- speed",
                "Space  play/pause    q  quit",
            ]
        ]
    room = max(0, rows - len(head) - len(footer) - 2)
    body = body[:room]
    gap = max(0, min(4, (rows - len(head) - len(body) - len(footer)) // 2))
    lines = head + [""] * gap + body + [""] * gap + footer
    margin = [""] * max(0, (rows - len(lines)) // 2)
    lines = margin + lines
    return (
        "\033[H"
        + "\r\n".join("\033[2K" + pad + line + RESET for line in lines[:rows])
        + "\033[J"
    )
