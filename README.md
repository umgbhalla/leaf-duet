# Duet

Run `duet` or choose **Duet: Resume Thinking in Systems** in the Rex palette.
It starts paused and selects the focus pane. Running it again returns to the same player.
Changes to the layout, emphasis, caption visibility, evidence display and speed persist.

Leaf shows the EPUB and marks the reading line on the left. The narrower audio pane shows a waveform centred on playback, one timed caption, the next section and the controls. Bold prefixes apply to the caption. Green marks shared words. Amber marks differences, estimates and moved passages. During audio-only passages, Leaf holds the last location and the audio pane shows the narration. Press `c` to hide ordinary captions. Each cue has one time range. The individual words have no separate timestamps.

## Controls

Use the focus pane. A click in the Leaf pane gives Leaf its normal scroll and quit controls.

| Key | Action |
| --- | --- |
| Space | Play or pause |
| Left / Right | Seek 5 seconds |
| H / L | Seek 30 seconds |
| [ / ] | Previous or next narrated section |
| t, then j/k and Enter | Jump to a section |
| j / k | Browse the EPUB independently |
| Enter / f | Seek to a linked paragraph or return to the narration |
| : | Enter seconds, mm:ss or h:mm:ss |
| g | Start at the opening credits |
| d | Next passage read out of order |
| v | Open a nearby numbered diagram in a Leaf tab. Press q there to return |
| m | Switch between side-by-side and stacked panes |
| b | Cycle light, strong and off |
| c / i | Toggle captions or shared word counts |
| - / + / = | Slow down, speed up or reset |
| ? / q | Help or quit |

Try `duet --at 30:29` for a moved box, `duet --at 44:10` for a diagram, or
`duet --layout stacked --bionic off`. The default layout is `side` with `light` emphasis.
Use `--background` to leave the selected Rex session alone. `--test` starts a separate muted player without saving its settings or position.

## Local installation

The project targets this Apple silicon Mac. The playback path uses Rex, Homebrew Python 3, mpv, and the system Python 3 for the extension. The private Leaf 0.22.0 core runs the API 1 command. The existing linked Leaf at ~/.local/bin/leaf opens original diagrams. API 1 accepts plain text and owns keyboard input. The companion pane handles styling and keys. The player uses a private socket pair for mpv. Closing the connection stops playback.

Run `./setup` to reinstall. It uses gh and shasum for the initial core download, copies the extension through Leaf, adds two launcher symlinks to ~/.local/bin and registers the action in ~/.config/rex/init.lua. The original Leaf executable is unchanged.

For this edition, regenerate with zsh from the project directory. Close Duet before replacing its index.

```sh
book="$HOME/Downloads/Thinking in Systems_ A Primer - Donella H. Meadows"
python3 transcribe.py "$book"/*.mp3 .local/captions
python3 align.py "$book"/*.epub "$book"/*.mp3 .local/captions
python3 waveform.py
python3 -m unittest -v
```

Transcription uses ffmpeg, ffprobe, whisper-cli and ~/.whisper-models/ggml-base.bin.
It resumes in ten-minute chunks. A timed SRT file can replace the caption directory in the align command.
The optional waveform cache uses one peak per 100 ms from ffmpeg. The combined narration.srt, book.json, settings.json and resume.json live under ~/.local/share/leaf-duet. Keep this directory private. The two original media files remain in Downloads.

## Matching and checks

The first pass chains unique four-word phrases in reading order, rejects isolated jumps and compares the words in the gaps. A second search checks weak and missing passages against nearby EPUB text. This catches boxes and lists that were read before or after their printed positions. The reader uses the playback clock to find the current cue after every seek.

| Cue classification | Count |
| --- | ---: |
| Direct | 7,962 |
| Moved | 179 |
| Approximate | 77 |
| Audio only | 43 |
| Total | 8,261 |

These counts describe assignments. A wrong transcript or a repeated quotation can still mislead the matcher. The page label gives the start of the paragraph. The index covers all seven chapters. It links 49 numbered diagrams to figure captions. The nearest diagram may differ from the one being discussed.

Tests cover a reordered passage, omitted text, unrelated narration, word emphasis, chapter navigation, terminal sizes, cue ordering and highlighted word membership. The live Rex tests used muted playback. No full manual listening pass was made.
