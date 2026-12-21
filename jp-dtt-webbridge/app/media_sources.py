from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class MediaSourceType:
    """Describes a source adapter without constraining future modalities.

    `capabilities` intentionally stays an open string->bool mapping. New
    pipelines (subtitle tracks, visual frames, metadata, remote controls, etc.)
    can be advertised without changing the session schema.
    """

    kind: str
    label: str
    description: str
    capabilities: dict[str, bool] = field(default_factory=dict)
    implemented: bool = True
    ingest: tuple[str, ...] = ("audio",)

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["ingest"] = list(self.ingest)
        return payload


_SOURCE_TYPES: dict[str, MediaSourceType] = {
    "local_media": MediaSourceType(
        kind="local_media",
        label="Local media",
        description="HTML5 media opened by the MediaBridge web player.",
        capabilities={
            "audio": True,
            "video": True,
            "subtitle_tracks": True,
            "timeline": True,
            "visual_frames": True,
        },
        ingest=("audio", "text"),
    ),
    "external_audio": MediaSourceType(
        kind="external_audio",
        label="External audio",
        description="Audio supplied by an external adapter.",
        capabilities={"audio": True, "video": False, "subtitle_tracks": False, "timeline": False, "visual_frames": False},
        ingest=("audio",),
    ),
    "system_audio": MediaSourceType(
        kind="system_audio",
        label="System audio",
        description="System-level audio capture supplied by a platform adapter.",
        capabilities={"audio": True, "video": False, "subtitle_tracks": False, "timeline": False, "visual_frames": False},
        implemented=False,
        ingest=("audio",),
    ),
    "mpv": MediaSourceType(
        kind="mpv",
        label="mpv external player",
        description="Media controlled through the external-player mpv adapter.",
        capabilities={"audio": True, "video": True, "subtitle_tracks": True, "timeline": True, "visual_frames": True, "remote_control": True},
        ingest=("audio", "text", "timeline"),
    ),
    "browser_tab": MediaSourceType(
        kind="browser_tab",
        label="Browser tab",
        description="A Chromium tab captured by the MediaBridge extension.",
        capabilities={
            "audio": True,
            "video": True,
            "subtitle_tracks": True,
            "timeline": False,
            "visual_frames": True,
        },
        ingest=("audio", "text"),
    ),
}


def list_media_source_types() -> list[MediaSourceType]:
    return list(_SOURCE_TYPES.values())


def get_media_source_type(kind: str) -> MediaSourceType | None:
    return _SOURCE_TYPES.get(str(kind or "").strip().lower())


def default_capabilities(kind: str) -> dict[str, bool]:
    source = get_media_source_type(kind)
    if source is None:
        return {"audio": True}
    return dict(source.capabilities)
