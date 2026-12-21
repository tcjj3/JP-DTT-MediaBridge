# mpv External Player Adapter — alpha7

alpha7 adds the first external-player adapter to JP-DTT MediaBridge.

The adapter is deliberately outside the translation core. mpv remains the player; the adapter only converts player state and extracted media information into the same MediaSession contracts already used by the web player and Chromium extension.

## Data paths

```text
mpv JSON IPC
  ├─ playback-time/full ───────────────> media clock
  ├─ pause / speed / path / track info -> source control
  ├─ sub-text + sub-start/sub-end ─────> MediaTextUnit(subtitle)
  └─ osd-overlay <───────────────────── translated/original presentation

local media file
  └─ FFmpeg companion decoder
       └─ 16 kHz mono PCM16 ───────────> /ingest/audio -> ASR
```

The FFmpeg process is a silent analysis tap. mpv continues to own normal playback and audio output.

## Why use mpv IPC

mpv's JSON IPC is designed for external control and exposes media position, selected tracks, subtitle text, pause/speed state and OSD commands without parsing terminal output.

The adapter supports:

- Unix-domain sockets on Linux/macOS
- Windows named pipes (`\\.\pipe\...`)
- launching a new mpv instance with an automatically generated IPC endpoint
- attaching to an already running mpv instance that was started with `--input-ipc-server`

## Install

The adapter has only two Python dependencies:

```bash
pip install -r external-player/requirements.txt
```

`mpv` and `ffmpeg` must be available on PATH unless explicit executable paths are supplied.

## Launch a local media file

```bash
python external-player/mpv_mediabridge.py \
  --launch "episode01.mkv" \
  --webbridge http://127.0.0.1:5220 \
  --target zh-Hans
```

Default alpha7 behavior:

- audio speech: FFmpeg companion enabled
- mpv text subtitles: enabled
- source language: auto
- target language: Simplified Chinese
- original overlay: off
- translation overlay: always

mpv's own subtitle renderer can therefore continue showing the original subtitle while MediaBridge adds the translated line as a separate OSD overlay.

## Attach to an existing mpv

Start mpv with an IPC endpoint.

Windows:

```text
mpv video.mkv --input-ipc-server=\\.\pipe\mediabridge-mpv
```

Then:

```text
python external-player/mpv_mediabridge.py \
  --ipc "\\.\pipe\mediabridge-mpv"
```

Linux/macOS:

```bash
mpv video.mkv --input-ipc-server=/tmp/mediabridge-mpv.sock
python external-player/mpv_mediabridge.py --ipc /tmp/mediabridge-mpv.sock
```

## Subtitle-only mode

If the file already has a text subtitle track and ASR is unnecessary:

```bash
python external-player/mpv_mediabridge.py \
  --launch video.mkv \
  --audio-mode none \
  --subtitle-mode mpv
```

This creates a MediaSession with `audio_speech=false` and `subtitle_tracks=true`; Whisper is not required.

## ASR-only mode

```bash
python external-player/mpv_mediabridge.py \
  --launch video.mkv \
  --audio-mode ffmpeg \
  --subtitle-mode none
```

## Language control

Automatic source language:

```text
--source-mode auto
```

Lock a known source language:

```text
--source-mode fixed --source-language ja
```

Choose target language:

```text
--target en
--target zh-Hant
```

## mpv subtitle extraction

alpha7 reads mpv's current text subtitle properties:

- `sub-text`
- `sub-start/full`
- `sub-end/full`
- `current-tracks/sub/id`
- `current-tracks/sub/lang`

The result enters MediaBridge as a normal `MediaTextUnit` with:

```text
modality   = subtitle
origin_kind = subtitle_track
temporal.domain = media
```

Bitmap subtitles such as PGS/DVD subtitles are **not** converted to text by mpv; `sub-text` is empty for those tracks. They remain a future Visual/OCR extractor case.

## FFmpeg companion audio

For local media the adapter reopens the same source with FFmpeg and emits:

```text
PCM s16le
16 kHz
mono
```

The input is rate-limited using FFmpeg `-readrate`, so the analysis tap follows the player rather than decoding the whole file immediately.

Selected mpv audio tracks are mapped through `current-tracks/audio/ff-index` when available. If mpv cannot expose an FFmpeg stream index, the adapter falls back to the first audio stream.

Network sources are intentionally refused by the companion decoder unless `--ffmpeg-network` is explicitly enabled. Reopening an authenticated or stateful network stream in a second process may not reproduce mpv's cookies/headers/session state.

## Timeline semantics

The adapter counts PCM samples accepted by the MediaSession and periodically sends:

```text
capture clock <-> mpv playback-time/full
```

A PCM sample clock measures media-content duration, not wall-clock speed. Therefore the calibration's nominal `playback_rate` remains 1.0 even when mpv plays at 2x; player speed is stored separately as metadata.

The adapter detects large playback-position jumps as seek events and resets the MediaSession timeline before restarting the FFmpeg companion at the new mpv position. Audio-track and speed changes also restart the companion and open a clean timeline segment.

## Overlay presentation

MediaBridge events are consumed by the adapter itself. Association/Fusion preference is respected, so an official subtitle can suppress an equivalent ASR observation at presentation time while both raw units remain stored.

The translated/original line is rendered back into the mpv window through `osd-overlay`.

Current alpha7 visibility options:

```text
--overlay-original always|off
--overlay-translation always|off
```

The browser-style `peek` state is not yet implemented for mpv.

## Validation boundary

The alpha7 build environment includes a real FFmpeg executable but no mpv executable. Validation therefore uses:

- a fake mpv-compatible JSON IPC server for runtime protocol / subtitle / OSD round trips;
- a real MediaBridge FastAPI server;
- a real FFmpeg process for companion PCM and timeline smoke tests.

The Windows named-pipe transport is implemented but cannot be runtime-tested from the Linux build container. A target Windows + mpv validation remains required for that transport.

## Current limitations

- Text subtitles only; bitmap subtitles need OCR/VisualText.
- FFmpeg companion audio is primarily designed for local files.
- The companion decoder is a second demux/decode path, not a raw decoded-audio tap inside mpv.
- mpv `ff-index` is the best available mapping to FFmpeg streams but is not guaranteed for every demuxer/container combination.
- alpha7 polls mpv properties at a short interval; a later adapter can switch more state to property observation/events.
- Visual frame extraction from mpv is not implemented yet.
- VLC and generic FFmpeg-player adapters remain future adapters behind the same MediaSource boundary.

## alpha10 · Corpus integration

The mpv adapter now declares `index_mode=library` and includes the current media `path` in source metadata. This makes mpv-backed local media a durable MediaAsset by default and preserves enough source information for a future automatic "reopen this scene in mpv" action.
