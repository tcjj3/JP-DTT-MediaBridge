from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from app.media_sources import get_media_source_type, list_media_source_types


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT.parent
ADAPTER_PATH = PACKAGE_ROOT / "external-player" / "mpv_mediabridge.py"


def _load_adapter():
    spec = importlib.util.spec_from_file_location("mediabridge_mpv_adapter", ADAPTER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_mpv_source_is_registered_as_multimodal_external_player():
    kinds = {item.kind for item in list_media_source_types()}
    assert "mpv" in kinds
    source = get_media_source_type("mpv")
    assert source is not None
    assert source.implemented is True
    assert source.capabilities["audio"] is True
    assert source.capabilities["subtitle_tracks"] is True
    assert source.capabilities["timeline"] is True
    assert source.capabilities["remote_control"] is True
    assert {"audio", "text", "timeline"} <= set(source.ingest)


def test_ffmpeg_companion_command_is_real_time_pcm16_mono_and_track_aware(tmp_path):
    adapter = _load_adapter()
    media = tmp_path / "lesson.mkv"
    media.write_bytes(b"")
    command = adapter.build_ffmpeg_command(
        "ffmpeg",
        str(media),
        start_seconds=12.5,
        speed=1.75,
        audio_ff_index=3,
    )
    joined = " ".join(command)
    assert "-readrate 1.750000" in joined
    assert "-ss 12.500000" in joined
    assert "-map 0:3" in joined
    assert "-ac 1" in joined
    assert "-ar 16000" in joined
    assert "-sample_fmt s16" in joined
    assert "-f s16le pipe:1" in joined


def test_ffmpeg_network_reopen_is_opt_in():
    adapter = _load_adapter()
    try:
        adapter.build_ffmpeg_command(
            "ffmpeg", "https://example.com/video.m3u8", start_seconds=0, speed=1
        )
    except ValueError as exc:
        assert "local media" in str(exc)
    else:
        raise AssertionError("network source should be rejected without explicit opt-in")


def test_mpv_subtitle_becomes_media_timed_subtitle_unit_and_normalizes_language():
    adapter = _load_adapter()
    payload = adapter.subtitle_unit_payload(
        source_id="source-1",
        text="明日は雨です",
        start_seconds=10.25,
        end_seconds=12.5,
        track_id=4,
        language="jpn",
    )
    assert payload["modality"] == "subtitle"
    assert payload["origin_kind"] == "subtitle_track"
    assert payload["source_language"] == "ja"
    assert payload["temporal"] == {
        "domain": "media",
        "start_ms": 10250,
        "end_ms": 12500,
    }
    assert payload["track_id"] == "mpv-sub-4"
    assert payload["unit_id"].startswith("mpv-sub-")


def test_mpv_overlay_state_preserves_fusion_preference_and_translation():
    adapter = _load_adapter()
    state = adapter.MpvOverlayState("zh-Hans")
    state.apply_event({
        "type": "media.text.upsert",
        "unit": {
            "unit_id": "asr-1",
            "text": "私は東京へ行きます",
            "modality": "audio",
            "origin_kind": "asr",
            "metadata": {"active": True},
            "translations": {},
        },
    })
    state.apply_event({
        "type": "media.text.upsert",
        "unit": {
            "unit_id": "sub-1",
            "text": "私は東京へ行きます",
            "modality": "subtitle",
            "origin_kind": "subtitle_track",
            "metadata": {"active": True},
            "translations": {},
        },
    })
    state.apply_event({
        "type": "media.association.upsert",
        "association": {
            "association_id": "assoc-1",
            "member_unit_ids": ["asr-1", "sub-1"],
            "preferred_unit_id": "sub-1",
        },
    })
    state.apply_event({
        "type": "media.translation",
        "unit_id": "sub-1",
        "target_language": "zh-Hans",
        "translation": {"text": "我明天去东京"},
    })
    unit = state.best_dialogue_unit()
    assert unit is not None and unit["unit_id"] == "sub-1"
    original, translated = state.texts(show_original=True, show_translation=True)
    assert original == "私は東京へ行きます"
    assert translated == "我明天去东京"


def test_mpv_adapter_has_cross_platform_ipc_subtitle_clock_and_osd_paths():
    text = ADAPTER_PATH.read_text(encoding="utf-8")
    assert "asyncio.open_unix_connection" in text
    assert "WaitNamedPipeW" in text and "CreateFileW" in text
    assert 'get_property("sub-text"' in text or 'self._property("sub-text"' in text
    assert '"playback-time/full"' in text
    assert '"current-tracks/sub/lang"' in text
    assert '"current-tracks/audio/ff-index"' in text
    assert '"_name": "osd-overlay"' in text
    assert '"source_domain": "capture"' in text
    assert '"target_domain": "media"' in text
    assert '"playback_rate": 1.0' in text


def test_mpv_json_ipc_client_uses_newline_json_and_named_osd_overlay(tmp_path):
    import asyncio
    import json
    import os

    if os.name == "nt":
        return
    adapter = _load_adapter()

    async def run():
        sock = tmp_path / "mpv.sock"
        seen = []

        async def handler(reader, writer):
            try:
                while True:
                    line = await reader.readline()
                    if not line:
                        break
                    message = json.loads(line)
                    seen.append(message)
                    command = message.get("command")
                    data = None
                    if command == ["get_property", "mpv-version"]:
                        data = "0.42.0"
                    elif command and isinstance(command, list) and command[0] == "escape-ass":
                        data = command[1]
                    writer.write(json.dumps({
                        "request_id": message.get("request_id"),
                        "error": "success",
                        "data": data,
                    }).encode() + b"\n")
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_unix_server(handler, path=str(sock))
        client = adapter.MpvIpcClient(str(sock))
        try:
            await client.connect()
            assert await client.request(["get_property", "mpv-version"]) == "0.42.0"
            await client.set_overlay("hello")
            assert await client.escape_ass("x{y}") == "x{y}"
        finally:
            await client.close()
            server.close()
            await server.wait_closed()
        osd = next(item for item in seen if isinstance(item.get("command"), dict) and item["command"].get("_name") == "osd-overlay")
        assert osd["command"]["format"] == "ass-events"
        assert osd["command"]["id"] == adapter.DEFAULT_OVERLAY_ID

    asyncio.run(run())
