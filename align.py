"""Build a local text/audio index from an EPUB and timed captions."""

import argparse
import json
import posixpath
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from bisect import bisect_left, bisect_right
from collections import Counter
from difflib import SequenceMatcher
from itertools import groupby, pairwise
from pathlib import Path
from urllib.parse import unquote

HOME = Path.home() / ".local/share/leaf-duet"
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


def clean(text):
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def words(text):
    return [
        m[0].casefold().replace("’", "").replace("'", "") for m in TOKEN.finditer(text)
    ]


def epub(path):
    paragraphs, sections = [], []
    with zipfile.ZipFile(path) as book:
        root = (
            ET.fromstring(book.read("META-INF/container.xml"))
            .find(".//{*}rootfile")
            .get("full-path")
        )
        opf = ET.fromstring(book.read(root))
        title = opf.findtext(".//{*}title") or path.stem
        manifest = {
            item.get("id"): item.get("href") for item in opf.findall(".//{*}item")
        }
        for item in opf.findall(".//{*}itemref"):
            href = unquote(manifest[item.get("idref")])
            name = posixpath.normpath(posixpath.join(posixpath.dirname(root), href))
            body = ET.fromstring(book.read(name)).find(".//{*}body")
            if body is None:
                continue
            start = len(paragraphs)
            label = None
            page = ""
            image = None
            for node in body.iter():
                if node.get("role") == "doc-pagebreak":
                    page = node.get("aria-label", "")
                tag = node.tag.split("}")[-1]
                if tag == "img" and node.get("src"):
                    image = posixpath.normpath(
                        posixpath.join(
                            posixpath.dirname(name), unquote(node.get("src"))
                        )
                    )
                if tag not in (
                    "p",
                    "h1",
                    "h2",
                    "h3",
                    "h4",
                    "h5",
                    "h6",
                    "figcaption",
                    "li",
                    "dt",
                    "dd",
                    "td",
                    "th",
                ):
                    continue
                if (
                    tag in ("li", "td", "th", "dd", "figcaption")
                    and node.find(".//{*}p") is not None
                ):
                    continue
                for ref in node.iter():
                    if ref.get("class") == "en-ref" or ref.get("href", "").startswith(
                        "#fn"
                    ):
                        ref.text = ""
                        del ref[:]
                br = node.find('.//{*}span[@role="doc-pagebreak"]')
                if (
                    br is not None
                    and not (node.text or "").strip()
                    and len(node)
                    and node[0] is br
                ):
                    page = br.get("aria-label", "")
                text = clean("".join(node.itertext()))
                if not words(text):
                    continue
                if not label and (
                    tag.startswith("h")
                    or node.get("class") in ("CT", "PT", "FM-BM-Head", "BMH")
                ):
                    label = text.title() if text.isupper() else text
                paragraphs.append(
                    {"text": text, "page": page, "section": len(sections)}
                )
                if image and node.get("class", "").lower().startswith("caption"):
                    paragraphs[-1]["figure"] = image
                    image = None
            if len(paragraphs) > start:
                fallback = Path(href).stem.replace("_", " ").title()
                sections.append({"name": label or fallback, "p": start, "src": href})
    return clean(title), sections, paragraphs


def seconds(timestamp):
    h, m, s = timestamp.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def captions(path, duration):
    files = (
        sorted(path.glob("[0-9][0-9][0-9][0-9][0-9].srt")) if path.is_dir() else [path]
    )
    cues = []
    for f in files:
        offset = int(f.stem) if path.is_dir() else 0
        for block in re.split(r"\n\s*\n", f.read_text(encoding="utf-8-sig").strip()):
            match = re.search(
                r"(\d+:\d+:\d+[.,]\d+)\s+-->\s+(\d+:\d+:\d+[.,]\d+).*\n", block
            )
            if not match:
                continue
            start, end = (seconds(t) + offset for t in match.groups())
            text = clean(re.sub("<[^>]+>", "", block[match.end() :]))
            end = min(duration, end, offset + 600 if path.is_dir() else duration)
            if text and start < end:
                cues.append({"t": round(start, 3), "end": round(end, 3), "text": text})
    if not cues or any(b["t"] < a["t"] for a, b in pairwise(cues)):
        raise ValueError("Expected ordered SRT captions with timestamps.")
    return cues


def anchors(audio, book):
    # Unique four-word phrases vote for a shared clock. Recover the longest
    # increasing chain so a repeated quote cannot pull a whole chapter back.
    def unique(tokens):
        index = {}
        for i in range(len(tokens) - 3):
            key = tuple(tokens[i : i + 4])
            index[key] = i if key not in index else -1
        return index

    locations = unique(book)
    chain, tails, parents = [], [], []
    for key, a in unique(audio).items():
        b = locations.get(key, -1)
        if min(a, b) < 0:
            continue
        j = bisect_left(tails, b)
        parents.append((a, b, chain[j - 1] if j else -1))
        if j == len(chain):
            tails.append(b)
            chain.append(len(parents) - 1)
        else:
            tails[j] = b
            chain[j] = len(parents) - 1
    result = []
    pos = chain[-1] if chain else -1
    while pos >= 0:
        a, b, pos = parents[pos]
        result.append((a, b))
    return result[::-1]


def recover(cues, starts, book):
    """Search around each gap independently for reordered boxes and lists."""
    recovered = 0
    for missing, group in groupby(
        range(len(cues)), key=lambda i: cues[i]["kind"] != "match"
    ):
        if not missing:
            continue
        ids = list(group)
        if not ids[0] or ids[-1] + 1 == len(cues):
            continue
        prev, nxt = cues[ids[0] - 1], cues[ids[-1] + 1]
        left = starts[prev["p"]] + prev["word"]
        right = starts[nxt["p"]] + nxt["word"]
        if right - left > 1500:
            continue
        lo, hi = max(0, left - 1100), min(len(book), right + 1100)
        tokens = [w for i in ids for w in words(cues[i]["text"])]
        matcher = SequenceMatcher(None, tokens, book[lo:hi], autojunk=False)
        evidence = {}
        for a, b, n in matcher.get_matching_blocks():
            if n >= 4 or (n >= 2 and len(tokens) <= 15):
                for j in range(n):
                    evidence[a + j] = lo + b + j
        if len(evidence) < 5:
            continue
        cursor = 0
        for i in ids:
            c = cues[i]
            end = cursor + c["n"]
            local = [evidence[k] for k in range(cursor, end) if k in evidence]
            # Short ASR fragments may be supported by a phrase on each side.
            if len(local) >= max(1, c["n"] * 0.45) and (
                len(local) >= 4
                or sum(k in evidence for k in range(cursor - 4, end + 4)) >= 5
            ):
                w = local[len(local) // 2]
                p = bisect_right(starts, w) - 1
                c.update(
                    kind="aside" if w < left or w > right else "near",
                    p=p,
                    word=w - starts[p],
                    shared=len(local),
                )
                c["marks"] = [
                    j - starts[p] for j in local if bisect_right(starts, j) - 1 == p
                ]
                recovered += len(local)
            cursor = end
    return recovered


def align(paragraphs, cues):
    audio, book, starts = [], [], []
    for p in paragraphs:
        starts.append(len(book))
        book.extend(words(p["text"]))
    for cue in cues:
        cue["offset"] = len(audio)
        audio.extend(words(cue["text"]))
    if not book or not audio:
        raise ValueError("No usable words.")
    pairs = anchors(audio, book)

    # Reject isolated coincidental matches far from both neighbouring paths.
    def near(x, y):
        da, db = y[0] - x[0], y[1] - x[1]
        return 0 < da <= 90 and 0 < db <= 90 and abs(da - db) <= max(8, da * 0.5)

    strong = [
        pt
        for i, pt in enumerate(pairs)
        if (i and near(pairs[i - 1], pt))
        or (i + 1 < len(pairs) and near(pt, pairs[i + 1]))
        or (len(audio) < 35 and len(pairs) == 1)
    ]
    hits = {}
    for a, b in strong:
        for k in range(4):
            hits[a + k] = b + k
    fixed = sorted(hits.items())
    # Complete holes using bounded exact subsequences. Never interpolate
    # through a long omission, a chapter boundary or an unmatched outro.
    bounds = [(-1, -1)] + fixed + [(len(audio), len(book))]
    for (a, b), (u, v) in pairwise(bounds):
        if u <= a + 1 or v <= b + 1:
            continue
        left, right = a + 1, b + 1
        if u - left > 350 or v - right > 450:
            windows = [
                (left, min(left + 80, u), right, min(right + 100, v)),
                (max(left, u - 80), u, max(right, v - 100), v),
            ]
        else:
            windows = [(left, u, right, v)]
        for x, y, m, n in windows:
            for i, j, size in SequenceMatcher(
                None, audio[x:y], book[m:n], autojunk=False
            ).get_matching_blocks():
                if size >= 3 or (size and max(u - a, v - b) < 18 and abs(i - j) <= 3):
                    for k in range(size):
                        hits.setdefault(x + i + k, m + j + k)
    # A fixed anchor always wins if two gap windows overlap.
    last = -1
    for i in sorted(hits):
        if hits[i] <= last:
            del hits[i]
        else:
            last = hits[i]
    points = sorted(hits)
    freq = Counter(book)
    for cue in cues:
        a = cue.pop("offset")
        u = a + len(words(cue["text"]))
        l, r = bisect_left(points, a), bisect_left(points, u)
        direct = points[l:r]
        share = len(direct) / max(1, u - a)
        state = "audio"
        w = None
        if (
            direct
            and share >= 0.55
            and (
                len(direct) >= 3
                or (l and r < len(points) and points[r] - points[l - 1] < 10)
            )
        ):
            state = "match"
            w = hits[direct[len(direct) // 2]]
        elif direct and (len(direct) >= 3 or any(freq[audio[i]] <= 12 for i in direct)):
            state = "near"
            w = hits[direct[len(direct) // 2]]
        elif l and r < len(points):
            lo, hi = points[l - 1], points[r]
            gap = hits[hi] - hits[lo]
            if hi - lo <= 9 and 0 < gap <= 13 and abs(gap - (hi - lo)) <= 7:
                state = "near"
                w = hits[lo] + round(gap * ((a + u - 1) / 2 - lo) / (hi - lo))
        p = bisect_right(starts, w) - 1 if w is not None else None
        if p is not None:
            cue["marks"] = [
                hits[i] - starts[p]
                for i in direct
                if bisect_right(starts, hits[i]) - 1 == p
            ]
        cue.update(
            p=p,
            word=w - starts[p] if p is not None else None,
            kind=state,
            shared=len(direct),
            n=u - a,
        )
    # Sparse credit lines often share a publisher name with a distant
    # copyright page. Only trust weak evidence between reliable matches.
    for ordering in (cues, reversed(cues)):
        for cue in ordering:
            if cue["kind"] == "match":
                break
            cue.update(p=None, word=None, kind="audio", marks=[])
    extra = recover(cues, starts, book)
    return {
        "recovered_words": extra,
        "unique_phrases": len(strong),
        "audio_words": len(audio),
        "book_words": len(book),
        "linked_words": len(hits),
        "states": dict(Counter(c["kind"] for c in cues)),
    }


def srt_stamp(t):
    seconds, ms = divmod(round(t * 1000), 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{sec:02},{ms:03}"


def export_srt(cues, path):
    tmp = path.with_suffix(".srt.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for i, c in enumerate(cues, 1):
            f.write(
                f"{i}\n{srt_stamp(c['t'])} --> {srt_stamp(c['end'])}\n{c['text']}\n\n"
            )
    tmp.replace(path)


def build(epub_file, audio, subs, out):
    duration = float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                audio,
            ]
        )
    )
    title, sections, ps = epub(epub_file)
    if subs.is_dir():
        identity = json.loads((subs / "source.json").read_text())
        if identity[:3] != [
            str(audio.resolve()),
            audio.stat().st_size,
            audio.stat().st_mtime_ns,
        ]:
            raise ValueError("Captions belong to a different audio file.")
    cues = captions(subs, duration)
    stats = align(ps, cues)
    if not stats["unique_phrases"]:
        raise ValueError("No reliable phrase anchors. Check the EPUB and captions.")
    for c in cues:
        if c["kind"] in ("match", "aside"):
            p = ps[c["p"]]
            p.setdefault("t", c["t"])
            if c["kind"] == "match":
                sections[p["section"]].setdefault("t", c["t"])
    data = {
        "title": title,
        "sections": sections,
        "paragraphs": ps,
        "cues": cues,
        "duration": duration,
        "audio": str(audio.resolve()),
        "epub": str(epub_file.resolve()),
        "stats": stats,
    }
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(out)
    if out == HOME / "book.json":
        export_srt(cues, HOME / "narration.srt")
    print(stats)
    for s in sections:
        print(f"{s.get('t', '-')!s:>7}  {s['name']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("epub_file", "audio", "subs"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--out", type=Path, default=HOME / "book.json")
    build(**vars(parser.parse_args()))
