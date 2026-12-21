# JP-DTT WebBridge — MediaBridge v0.2.0-alpha24

WebBridge is the source-neutral orchestration layer of JP-DTT MediaBridge.

The public clean-room baseline intentionally contains no built-in adapter for a specific broadcast or streaming service. Media enters through user-controlled sources such as local files, the Chromium extension, sidecar/native subtitle paths, or external-player integration.

## Core paths

- local browser-playable audio/video
- Chromium tab audio and subtitle integration
- SRT / WebVTT / ASS / SSA sidecar subtitles
- generic MediaSession / MediaTextUnit processing
- ASR and translation routing
- timeline calibration and association/fusion
- corpus, semantic graph, phrase mining and practice/SRS
- learner microphone capture and transcript-agreement assessment
- Raw Compute Worker bridge for GPU-heavy ASR / local translation

## Setup

```bash
python -m venv .venv
# activate the environment
pip install -r requirements.txt
cp .env.example .env   # Windows: copy .env.example .env
```

Set a private compute token in `.env`:

```text
JP_DTT_COMPUTE_TOKEN=<your-long-random-token>
JP_DTT_COMPUTE_URL=http://127.0.0.1:5233
```

The Raw Compute Worker must use the same token. Historical public placeholders are rejected.

Start WebBridge:

```bash
python run.py
```

The default bind is loopback. If you deliberately expose WebBridge or the compute worker beyond localhost, configure network controls appropriate to that environment.

## Media-source boundary

Provider-specific acquisition logic is intentionally outside this public repository. A private or separately distributed adapter may translate an authorized source into the generic MediaSession contracts, but the core does not embed site-specific endpoints, authentication recovery, cookies, or stream-resolution logic.

## Validation

The clean-room public baseline retains the generic automated test suites. Provider-specific tests from the private development history are intentionally excluded. See the repository root README and `CURRENT-STATUS.md` for the current validation ledger and real-environment gates.
