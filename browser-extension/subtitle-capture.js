(() => {
  if (globalThis.__MEDIA_BRIDGE_SUBTITLE_CAPTURE__) return;
  globalThis.__MEDIA_BRIDGE_SUBTITLE_CAPTURE__ = true;

  const state = {
    enabled: false,
    active: new Map(),
    prefetched: new Set(),
    timer: null,
  };

  function hashText(text) {
    let hash = 2166136261;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function cueText(cue) {
    return String(cue?.text || "")
      .replace(/<[^>]+>/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function trackId(mediaIndex, trackIndex, track) {
    const language = track?.language || "und";
    const label = track?.label || track?.kind || `track-${trackIndex}`;
    return `html5:${mediaIndex}:${trackIndex}:${language}:${label}`;
  }

  function unitForCue(mediaIndex, trackIndex, track, cue, active = true) {
    const text = cueText(cue);
    if (!text) return null;
    const startMs = Math.max(0, Math.round(Number(cue.startTime || 0) * 1000));
    const endMs = Math.max(startMs + 1, Math.round(Number(cue.endTime || cue.startTime || 0) * 1000));
    const trackKey = trackId(mediaIndex, trackIndex, track);
    const unitId = `native-subtitle:${trackKey}:${startMs}:${endMs}:${hashText(text)}`;
    return {
      unit_id: unitId,
      revision: 1,
      stability: "final",
      text,
      source_language: track?.language || null,
      language_probability: track?.language ? 1 : null,
      language_mode: "single",
      modality: "subtitle",
      origin_kind: "subtitle_track",
      temporal: {
        domain: "media",
        start_ms: startMs,
        end_ms: endMs,
      },
      track_id: trackKey,
      metadata: {
        extractor: "html5_text_track",
        track_label: track?.label || null,
        track_kind: track?.kind || null,
        track_mode: track?.mode || null,
      },
      translate: true,
      active,
    };
  }

  async function sendUpsert(unit) {
    await chrome.runtime.sendMessage({ type: "mediabridge.extractor.text.upsert", unit }).catch(() => {});
  }

  async function sendRemove(unitId) {
    await chrome.runtime.sendMessage({ type: "mediabridge.extractor.text.remove", unitId }).catch(() => {});
  }

  function scan() {
    if (!state.enabled) return;
    const next = new Map();
    const mediaElements = [...document.querySelectorAll("video, audio")];

    mediaElements.forEach((media, mediaIndex) => {
      const tracks = media.textTracks ? Array.from(media.textTracks) : [];
      const now = Number(media.currentTime || 0);
      const prefetchEnd = now + 15;
      tracks.forEach((track, trackIndex) => {
        // Do not mutate track.mode. If a site exposes a native text track as
        // hidden/showing we can read activeCues/cues without changing page behavior.
        if (track.mode === "disabled") return;

        const allCues = track.cues ? Array.from(track.cues) : [];
        for (const cue of allCues) {
          if (Number(cue.startTime) <= now || Number(cue.startTime) > prefetchEnd) continue;
          const unit = unitForCue(mediaIndex, trackIndex, track, cue, false);
          if (!unit || state.prefetched.has(unit.unit_id)) continue;
          state.prefetched.add(unit.unit_id);
          sendUpsert(unit);
        }

        const activeCues = track.activeCues ? Array.from(track.activeCues) : [];
        for (const cue of activeCues) {
          const unit = unitForCue(mediaIndex, trackIndex, track, cue, true);
          if (!unit) continue;
          next.set(unit.unit_id, unit);
          state.prefetched.add(unit.unit_id);
          if (!state.active.has(unit.unit_id)) sendUpsert(unit);
        }
      });
    });

    for (const unitId of state.active.keys()) {
      if (!next.has(unitId)) sendRemove(unitId);
    }
    state.active = next;
  }

  function stop() {
    clearInterval(state.timer);
    state.timer = null;
    for (const unitId of state.active.keys()) sendRemove(unitId);
    state.active.clear();
    state.prefetched.clear();
  }

  function start({ resync = false } = {}) {
    if (resync) {
      for (const unitId of state.active.keys()) sendRemove(unitId);
      state.active.clear();
      state.prefetched.clear();
    }
    if (!state.timer) state.timer = setInterval(scan, 250);
    scan();
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message?.type !== "mediabridge.subtitle.state") return;
    state.enabled = Boolean(message.enabled);
    if (state.enabled) start({ resync: Boolean(message.resync) });
    else stop();
  });
})();
