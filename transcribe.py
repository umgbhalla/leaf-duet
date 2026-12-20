"""Make restartable local Whisper captions from a long recording."""

import argparse
import json
import subprocess
from pathlib import Path


def transcribe(audio, directory, model):
    directory.mkdir(parents=True, exist_ok=True)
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
    identity = [
        str(audio.resolve()),
        audio.stat().st_size,
        audio.stat().st_mtime_ns,
        str(model.resolve()),
    ]
    info = directory / "source.json"
    if info.exists() and json.loads(info.read_text()) != identity:
        raise ValueError(
            "Use a fresh caption directory for a different recording or model."
        )
    info.write_text(json.dumps(identity))
    for offset in range(0, int(duration + 0.999), 600):
        base = directory / f"{offset:05}"
        if base.with_suffix(".srt").exists():
            continue
        print(offset, "/", duration, flush=True)
        wav = base.with_suffix(".wav")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(offset),
                "-i",
                audio,
                "-t",
                "600",
                "-ar",
                "16000",
                "-ac",
                "1",
                wav,
            ],
            check=True,
        )
        try:
            subprocess.run(
                [
                    "whisper-cli",
                    "-m",
                    model,
                    "-l",
                    "en",
                    "-bs",
                    "1",
                    "-bo",
                    "1",
                    "-nf",
                    "-ml",
                    "58",
                    "-sow",
                    "-osrt",
                    "-of",
                    str(base) + ".part",
                    wav,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            base.with_suffix(".part.srt").replace(base.with_suffix(".srt"))
        finally:
            wav.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--model", type=Path, default=Path.home() / ".whisper-models/ggml-base.bin"
    )
    transcribe(**vars(parser.parse_args()))
