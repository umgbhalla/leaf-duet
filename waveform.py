"""Cache a mono peak every 100 ms for the playback pane."""

import json
import subprocess
from pathlib import Path

from duet.duet import HOME


def cache_path(audio):
    info = Path(audio).stat()
    return HOME / f"peaks-{info.st_size}-{info.st_mtime_ns}.bin"


def build(audio):
    dest = cache_path(audio)
    tmp = dest.with_suffix(".tmp")
    with (
        subprocess.Popen(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                audio,
                "-vn",
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "u8",
                "-",
            ],
            stdout=subprocess.PIPE,
        ) as proc,
        tmp.open("wb") as out,
    ):
        while chunk := proc.stdout.read(800):
            out.write(bytes([max(max(chunk) - 128, 128 - min(chunk))]))
        if proc.wait():
            raise RuntimeError("Could not decode the audio for the waveform")
    tmp.replace(dest)
    print(f"{dest.stat().st_size / 10:.1f} seconds of peaks")


if __name__ == "__main__":
    build(json.loads((HOME / "book.json").read_text())["audio"])
