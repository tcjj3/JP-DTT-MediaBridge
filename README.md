# JP-DTT MediaBridge

**Current public baseline: v0.2.0-alpha24-r4**

JP-DTT MediaBridge is a local-first media intelligence bridge for realtime ASR, translation, subtitle fusion, semantic corpus construction, adaptive language practice, and heterogeneous local compute.

It started from a Japanese live-media translation path and has evolved into a source-neutral MediaSession architecture that can combine browser media, DOM/native subtitles, local/external players, ASR, translation, semantic indexing and learner practice while keeping evidence, interpretation and learner attempts as separate layers.

## What is implemented

- Local/generic MediaSession and browser media source paths
- Audio ASR and translation routing
- Native/sidecar and DOM subtitle ingestion
- Association/Fusion and timeline calibration
- SQLite Media Corpus with FTS/search and semantic-provider interfaces
- Expression graph, phrase mining and phrase semantic graph
- Practice Library / Runner, adaptive review and SRS
- Learner microphone PCM contract, learner ASR and transcript-agreement assessment
- Realtime interpretation policies and pluggable Semantic Commit Advisors
- Chromium extension and mpv external-player adapter boundaries
- Separate Raw Compute Worker for GPU-heavy ASR / local LLM translation

See [CURRENT-STATUS.md](CURRENT-STATUS.md) for the authoritative capability and validation ledger.

## Architecture

```text
Media / subtitle sources
        |
        v
   MediaSession
        |
        +--> Association / Fusion --> Timeline Calibration
        |                              |
        |                              v
        +--------------------------> ASR / Translation
                                       |
                                       v
                              Realtime Interpretation
                                       |
                  +--------------------+-------------------+
                  v                                        v
             Media Corpus                           Output / Overlay
                  |
       Phrase / semantic graph
                  |
            Practice / SRS
                  |
        Learner audio assessment

WebBridge <---- authenticated HTTP ----> Raw Compute Worker
                                           |
                                 Whisper / llama.cpp / local models
```

Detailed design documents are under [`docs/architecture`](docs/architecture) and [`docs/features`](docs/features).

## Components

| Component | Purpose |
| --- | --- |
| `jp-dtt-webbridge/` | FastAPI/WebBridge application, media/corpus/practice APIs and orchestration |
| `jp-dtt-raw-compute-server/` | GPU/host compute worker for ASR and local translation |
| `browser-extension/` | Chromium tab capture, subtitle adapters and overlay integration |
| `external-player/` | External-player integration; currently mpv-oriented |
| `docs/` | Current architecture and feature documentation |


## Public clean-room boundary

This repository intentionally excludes provider-specific acquisition implementations and their development history. The public core does not ship site-specific endpoints, authentication-recovery logic, cookies, CDN allowlists, or stream-resolution adapters. Authorized source adapters can be implemented separately against the generic MediaSession boundary.

## Security: compute token is explicit

The public package does **not** ship a usable shared compute token. Configure the same private ASCII token on WebBridge and Raw Compute Worker:

```text
JP_DTT_COMPUTE_TOKEN=<your-long-random-token>
```

The historical `jp-dtt-local-raw-http-v1` token and the old `replace-with-a-long-random-token` placeholder are rejected. Do not expose the Raw Compute Worker to untrusted networks merely because token authentication is enabled; source-IP/CIDR filtering remains part of the transport boundary.

## Quick start

The project has two Python environments because WebBridge and the Raw Compute Worker may run on different machines.

### WebBridge

```bash
cd jp-dtt-webbridge
python -m venv .venv
# activate the virtual environment
pip install -r requirements.txt
cp .env.example .env   # Windows: copy .env.example .env
# edit .env and set JP_DTT_COMPUTE_TOKEN plus the compute URL
python run.py
```

Language/model dependencies are intentionally split from the core environment; see [`jp-dtt-webbridge/README.md`](jp-dtt-webbridge/README.md).

### Raw Compute Worker

```bash
cd jp-dtt-raw-compute-server
python -m venv .venv
# activate the virtual environment
pip install -r requirements-worker.txt
cp .env.example .env   # Windows: copy .env.example .env
# edit .env and set the same JP_DTT_COMPUTE_TOKEN
python worker.py
```

See [`jp-dtt-raw-compute-server/README.md`](jp-dtt-raw-compute-server/README.md) for faster-whisper, llama.cpp, routed-host and Windows-specific setup.

## Validation status

Clean-room public validation:

- WebBridge: **184 / 184 passed**
- Raw Compute Worker: **40 / 40 passed**
- Total: **224 / 224 passed**
- Python compile and JavaScript syntax checks: **PASS**

Five legacy provider/HLS-specific tests from the private development baseline are intentionally absent because the corresponding provider-specific implementation is not part of this public clean-room tree.

This clean-room public repository keeps explicit real-environment validation gates. Implemented browser microphone, real Chromium tab behavior, Windows mpv named-pipe integration, concrete semantic/TTS providers and the target Windows shared-VRAM llama-server path are not represented as fully validated until tested in those environments. See [CURRENT-STATUS.md](CURRENT-STATUS.md).

## Historical records

The alpha1 -> alpha24-r4 README snapshots, changed-file manifests, package manifests, test records and hotfix notes are preserved under [`docs/history`](docs/history). They are historical evidence, not the current source of truth.

## License

No open-source license has been selected for the repository yet. Until a license is explicitly added, normal copyright rules apply to this repository's original source code. Third-party tools and libraries used by the project retain their own licenses.
