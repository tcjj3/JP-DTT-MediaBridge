# External Player Adapters

## mpv (implemented in alpha7)

`mpv_mediabridge.py` bridges mpv JSON IPC to JP-DTT MediaBridge.

Quick start:

```bash
pip install -r requirements.txt
python mpv_mediabridge.py --launch "video.mkv" --webbridge http://127.0.0.1:5220
```

For an existing mpv instance, start mpv with `--input-ipc-server` and use `--ipc` instead of `--launch`.

Run `python mpv_mediabridge.py --help` for all options.

See the package-root `MPV-ADAPTER.md` for architecture, timing semantics and limitations.
