# Third-Party Notices

JP-DTT MediaBridge is distributed under the MIT License for the original source code contained in this repository.

The project interoperates with or optionally depends on third-party software and libraries. Those projects are independent works and remain subject to their own licenses and copyright notices. The MIT License of this repository does not relicense them.

## Python dependencies

The WebBridge and Raw Compute Worker use separately installed Python packages, including:

- FastAPI
- Uvicorn
- HTTPX
- NumPy
- python-dotenv
- faster-whisper and its transitive runtime dependencies

These packages are installed from their respective distributions and are not vendored into this repository.

## External runtimes and tools

Optional integration paths may interoperate with independently installed software such as:

- Chromium-family browsers and browser extension APIs
- mpv
- FFmpeg
- llama.cpp tools such as llama-server or llama-cli
- local ASR and language models selected by the operator

These external programs, runtimes, models, and their associated assets are not relicensed by JP-DTT MediaBridge. Users are responsible for complying with the licenses and terms applicable to the particular third-party components they install or use.

## Clean-room publication boundary

The public repository was rebuilt as a clean-room publication tree and does not include the provider-specific acquisition implementation or its previous Git history. See `PUBLIC-CLEANROOM-AUDIT.md` for the recorded publication boundary and validation status.

No bundled third-party source component requiring a separate source notice was identified in the public clean-room tree during the publication provenance audit. If such a component is added in the future, its required attribution and license text should be recorded here or alongside that component.
