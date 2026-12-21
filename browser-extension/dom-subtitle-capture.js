(() => {
  if (globalThis.__MEDIA_BRIDGE_DOM_SUBTITLE_CAPTURE__) return;
  globalThis.__MEDIA_BRIDGE_DOM_SUBTITLE_CAPTURE__ = true;

  const state = {
    enabled: false,
    activeByKey: new Map(),
    observer: null,
    timer: null,
    scanScheduled: false,
  };

  function hashText(text) {
    let hash = 2166136261;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function spatialAnchor(rect) {
    if (!rect || !rect.viewportWidth || !rect.viewportHeight) return null;
    return {
      coordinate_space: "viewport_normalized",
      x: Math.max(0, Math.min(1, rect.x / rect.viewportWidth)),
      y: Math.max(0, Math.min(1, rect.y / rect.viewportHeight)),
      width: Math.max(0, Math.min(1, rect.width / rect.viewportWidth)),
      height: Math.max(0, Math.min(1, rect.height / rect.viewportHeight)),
    };
  }

  function makeUnit(observation) {
    const text = String(observation.text || "").trim();
    if (!text) return null;
    const adapterId = observation.adapterId || "dom";
    const unitId = `dom-subtitle:${adapterId}:${hashText(`${observation.key}:${text}`)}`;
    const mediaTimeMs = Number(observation.mediaTimeMs);
    const temporal = Number.isFinite(mediaTimeMs)
      ? { domain: "media", start_ms: Math.max(0, Math.round(mediaTimeMs)), end_ms: null }
      : { domain: "capture", start_ms: Math.max(0, Math.round(performance.now())), end_ms: null };
    return {
      unit_id: unitId,
      revision: 1,
      stability: "final",
      text,
      source_language: observation.language || null,
      language_probability: observation.language ? 1 : null,
      language_mode: "single",
      modality: "subtitle",
      origin_kind: "dom_subtitle",
      temporal,
      spatial: spatialAnchor(observation.rect),
      track_id: `dom:${adapterId}`,
      metadata: {
        extractor: "dom_subtitle_adapter",
        adapter_id: adapterId,
        observed_at: Date.now(),
        ...(observation.metadata || {}),
      },
      translate: true,
      active: true,
    };
  }

  async function sendUpsert(unit) {
    await chrome.runtime.sendMessage({ type: "mediabridge.extractor.text.upsert", unit }).catch(() => {});
  }

  async function sendRemove(unitId) {
    await chrome.runtime.sendMessage({ type: "mediabridge.extractor.text.remove", unitId }).catch(() => {});
  }

  function scan() {
    state.scanScheduled = false;
    if (!state.enabled) return;
    const framework = globalThis.MediaBridgeDomSubtitleAdapters;
    if (!framework?.collect) return;
    const observations = framework.collect(document);
    const next = new Map();

    for (const observation of observations) {
      const unit = makeUnit(observation);
      if (!unit) continue;
      const previous = state.activeByKey.get(observation.key);
      next.set(observation.key, unit);
      if (!previous || previous.unit_id !== unit.unit_id) {
        if (previous?.unit_id) sendRemove(previous.unit_id);
        sendUpsert(unit);
      }
    }

    for (const [key, unit] of state.activeByKey) {
      if (!next.has(key)) sendRemove(unit.unit_id);
    }
    state.activeByKey = next;
  }

  function scheduleScan() {
    if (!state.enabled || state.scanScheduled) return;
    state.scanScheduled = true;
    setTimeout(scan, 60);
  }

  function start({ resync = false } = {}) {
    if (resync) stop(false);
    if (!state.observer) {
      state.observer = new MutationObserver(scheduleScan);
      state.observer.observe(document.documentElement || document, {
        subtree: true,
        childList: true,
        characterData: true,
        attributes: true,
        attributeFilter: ["class", "style", "aria-live", "aria-hidden"],
      });
    }
    if (!state.timer) state.timer = setInterval(scan, 750);
    scan();
  }

  function stop(removeActive = true) {
    clearInterval(state.timer);
    state.timer = null;
    state.observer?.disconnect();
    state.observer = null;
    state.scanScheduled = false;
    if (removeActive) {
      for (const unit of state.activeByKey.values()) sendRemove(unit.unit_id);
    }
    state.activeByKey.clear();
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message?.type !== "mediabridge.dom-subtitle.state") return;
    state.enabled = Boolean(message.enabled);
    if (state.enabled) start({ resync: Boolean(message.resync) });
    else stop(true);
  });
})();
