from __future__ import annotations

import json
import time
from types import SimpleNamespace

from app.language.compute_bridge import SharedFolderComputeBridge


def make_settings(root, timeout=0.12):
    return SimpleNamespace(
        compute_bridge_root=str(root),
        compute_bridge_poll_ms=10,
        compute_bridge_enabled=True,
        compute_bridge_heartbeat_timeout=timeout,
    )


def write_heartbeat(root, value):
    path = root / "heartbeat" / "host.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated_at_unix": value, "status": "ready", "asr_loaded": True}),
        encoding="utf-8",
    )


def test_wall_clock_skew_does_not_make_worker_offline(tmp_path):
    # Host timestamp can be hours behind the VM; the first observed changing
    # heartbeat is still considered live.
    write_heartbeat(tmp_path, time.time() - 3600)
    bridge = SharedFolderComputeBridge(make_settings(tmp_path))
    status = bridge.status()
    assert status["online"] is True
    assert status["heartbeat_liveness_mode"] == "monotonic_change_detection"
    assert status["heartbeat_clock_skew_seconds"] > 3500


def test_unchanged_heartbeat_eventually_expires(tmp_path):
    write_heartbeat(tmp_path, 100.0)
    bridge = SharedFolderComputeBridge(make_settings(tmp_path, timeout=0.05))
    assert bridge.status()["online"] is True
    time.sleep(0.07)
    assert bridge.status()["online"] is False


def test_changed_heartbeat_refreshes_liveness(tmp_path):
    write_heartbeat(tmp_path, 100.0)
    bridge = SharedFolderComputeBridge(make_settings(tmp_path, timeout=0.08))
    assert bridge.status()["online"] is True
    time.sleep(0.05)
    write_heartbeat(tmp_path, 101.0)
    assert bridge.status()["online"] is True
    time.sleep(0.05)
    assert bridge.status()["online"] is True
