(() => {
  if (window.__JP_DTT_MEDIABRIDGE_OVERLAY__) return;
  window.__JP_DTT_MEDIABRIDGE_OVERLAY__ = true;

  const host = document.createElement("div");
  host.id = "jp-dtt-mediabridge-overlay-host";
  host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647;";
  (document.documentElement || document.body).appendChild(host);

  function mountForFullscreen() {
    const target = document.fullscreenElement || document.documentElement || document.body;
    if (target && host.parentNode !== target) {
      try { target.appendChild(host); } catch {}
    }
  }
  document.addEventListener("fullscreenchange", mountForFullscreen, true);

  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `
    <style>
      :host { all: initial; }
      .wrap { position: fixed; left: 7%; right: 7%; bottom: 8%; display: flex; justify-content: center; pointer-events: none; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
      .panel { max-width: 1200px; border-radius: 14px; padding: 10px 16px 12px; background: rgba(0,0,0,.72); box-shadow: 0 8px 28px rgba(0,0,0,.30); backdrop-filter: blur(6px); text-align: center; }
      .status { font-size: 11px; opacity: .72; color: #d9e5ff; min-height: 14px; }
      .original { margin-top: 2px; color: #fff; font-size: clamp(20px, 2.1vw, 34px); font-weight: 650; line-height: 1.3; text-shadow: 0 2px 3px #000; }
      .translation { margin-top: 5px; color: #f7e9b7; font-size: clamp(18px, 1.8vw, 30px); font-weight: 550; line-height: 1.3; text-shadow: 0 2px 3px #000; }
      .hidden { display: none !important; }
      .partial { opacity: .82; }
      .visual-layer { position: fixed; inset: 0; pointer-events: none; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
      .visual-item { position: fixed; min-width: 80px; max-width: 44vw; transform: translateY(-2px); border-radius: 8px; padding: 5px 8px 6px; background: rgba(0,0,0,.72); box-shadow: 0 3px 14px rgba(0,0,0,.32); backdrop-filter: blur(4px); }
      .visual-original { color: #fff; font-size: clamp(13px, 1.25vw, 21px); font-weight: 650; line-height: 1.25; text-shadow: 0 1px 2px #000; }
      .visual-translation { margin-top: 3px; color: #f7e9b7; font-size: clamp(12px, 1.1vw, 19px); font-weight: 550; line-height: 1.25; text-shadow: 0 1px 2px #000; }
      @media (max-width: 700px) { .wrap { left: 3%; right: 3%; bottom: 10%; } .panel { padding: 8px 12px 10px; } .visual-item { max-width: 62vw; } }
    </style>
    <div class="visual-layer"></div>
    <div class="wrap hidden">
      <div class="panel">
        <div class="status"></div>
        <div class="original"></div>
        <div class="translation"></div>
      </div>
    </div>`;

  const visualLayer = root.querySelector(".visual-layer");
  const wrap = root.querySelector(".wrap");
  const status = root.querySelector(".status");
  const original = root.querySelector(".original");
  const translation = root.querySelector(".translation");

  const state = {
    config: { originalVisibility: "always", translationVisibility: "peek", targetLanguage: "zh-Hans" },
    units: new Map(),
    finalOrder: [],
    latestUnitId: null,
    presentedFinals: new Set(),
    presentingUnitId: null,
    presentationTimer: null,
    sweepTimer: null,
    originalPeekUntil: 0,
    translationPeekUntil: 0,
    hideTimer: null,
    running: false,
    visualNodes: new Map(),
    associations: new Map(),
    associationByUnit: new Map(),
  };

  function layerMode(layer) {
    return layer === "original" ? state.config.originalVisibility : state.config.translationVisibility;
  }

  function visible(layer) {
    const mode = layerMode(layer);
    if (mode === "always") return true;
    if (mode === "off") return false;
    const until = layer === "original" ? state.originalPeekUntil : state.translationPeekUntil;
    return Date.now() < until;
  }

  function targetVariant(unit) {
    return unit?.translations?.[state.config.targetLanguage || "zh-Hans"] || null;
  }

  function associationForUnit(unitId) {
    const associationId = state.associationByUnit.get(unitId);
    return associationId ? state.associations.get(associationId) : null;
  }

  function fusionSuppressed(unit) {
    if (!unit || isSpatialVisual(unit)) return false;
    const group = associationForUnit(unit.unit_id);
    const preferredId = group?.preferred_unit_id;
    if (!preferredId || preferredId === unit.unit_id) return false;
    return state.units.has(preferredId);
  }

  function applyAssociation(group) {
    if (!group?.association_id) return;
    const previous = state.associations.get(group.association_id);
    for (const unitId of previous?.member_unit_ids || []) {
      if (state.associationByUnit.get(unitId) === group.association_id) {
        state.associationByUnit.delete(unitId);
      }
    }
    state.associations.set(group.association_id, group);
    for (const unitId of group.member_unit_ids || []) {
      state.associationByUnit.set(unitId, group.association_id);
    }
    refreshPresentation();
  }

  function latestUnit() {
    if (state.latestUnitId && state.units.has(state.latestUnitId)) {
      const direct = state.units.get(state.latestUnitId);
      if (!fusionSuppressed(direct)) return direct;
    }
    return [...state.units.values()].reverse().find((unit) => !fusionSuppressed(unit)) || null;
  }

  function latestTranslatedFinal() {
    for (let i = state.finalOrder.length - 1; i >= 0; i -= 1) {
      const unit = state.units.get(state.finalOrder[i]);
      if (unit && !fusionSuppressed(unit) && targetVariant(unit)?.text) return unit;
    }
    return null;
  }

  function presentationDuration(unit) {
    const chars = String(unit?.text || "").length + String(targetVariant(unit)?.text || "").length;
    return Math.max(1200, Math.min(4300, 900 + chars * 24));
  }

  function isSpatialVisual(unit) {
    return unit?.modality === "visual" && unit?.spatial && unit.spatial.coordinate_space === "viewport_normalized";
  }

  function visualPosition(unit) {
    const box = unit?.spatial || {};
    const x = Math.max(0, Math.min(1, Number(box.x || 0)));
    const y = Math.max(0, Math.min(1, Number(box.y || 0)));
    const width = Math.max(0.04, Math.min(1 - x, Number(box.width || 0.2)));
    return { x, y, width };
  }

  function renderVisualUnit(unit) {
    if (!isSpatialVisual(unit)) return false;
    let node = state.visualNodes.get(unit.unit_id);
    if (!node) {
      node = document.createElement("div");
      node.className = "visual-item";
      const originalNode = document.createElement("div");
      originalNode.className = "visual-original";
      const translationNode = document.createElement("div");
      translationNode.className = "visual-translation";
      node.append(originalNode, translationNode);
      visualLayer.appendChild(node);
      state.visualNodes.set(unit.unit_id, node);
    }
    const position = visualPosition(unit);
    node.style.left = `${position.x * 100}%`;
    node.style.top = `${position.y * 100}%`;
    node.style.width = `${position.width * 100}%`;
    const variant = targetVariant(unit);
    const originalNode = node.querySelector(".visual-original");
    const translationNode = node.querySelector(".visual-translation");
    originalNode.textContent = unit.text || "";
    translationNode.textContent = variant?.text || "";
    originalNode.classList.toggle("hidden", !visible("original") || !unit.text);
    translationNode.classList.toggle("hidden", !visible("translation") || !variant?.text);
    node.classList.toggle("hidden", (!visible("original") || !unit.text) && (!visible("translation") || !variant?.text));
    return true;
  }

  function removeVisualUnit(unitId) {
    const node = state.visualNodes.get(unitId);
    if (node) node.remove();
    state.visualNodes.delete(unitId);
  }

  function refreshVisualUnits() {
    for (const unit of state.units.values()) {
      if (isSpatialVisual(unit)) renderVisualUnit(unit);
    }
  }

  function renderUnit(unit, { paired = false } = {}) {
    if (!unit || (!visible("original") && !visible("translation"))) {
      wrap.classList.add("hidden");
      return;
    }
    const variant = targetVariant(unit);
    original.textContent = unit.text || "";
    translation.textContent = variant?.text || "";
    original.classList.toggle("hidden", !visible("original") || !unit.text);
    translation.classList.toggle("hidden", !visible("translation") || !variant?.text);
    wrap.classList.toggle("partial", unit.stability === "partial" && !paired);
    wrap.classList.remove("hidden");

    clearTimeout(state.hideTimer);
    if (unit.stability === "final" && layerMode("translation") !== "always") {
      state.hideTimer = setTimeout(() => {
        if (state.presentingUnitId == null && state.latestUnitId === unit.unit_id) wrap.classList.add("hidden");
      }, 6500);
    }
  }

  function renderLatestOriginal() {
    renderUnit(latestUnit(), { paired: false });
  }

  function pumpAlwaysTranslation() {
    clearTimeout(state.sweepTimer);
    if (!visible("translation") || layerMode("translation") !== "always") {
      state.presentingUnitId = null;
      clearTimeout(state.presentationTimer);
      state.presentationTimer = null;
      renderLatestOriginal();
      return;
    }
    if (state.presentationTimer && state.presentingUnitId) {
      const current = state.units.get(state.presentingUnitId);
      if (current) renderUnit(current, { paired: true });
      return;
    }

    const now = Date.now();
    let waiting = false;
    for (const unitId of state.finalOrder) {
      if (state.presentedFinals.has(unitId)) continue;
      const unit = state.units.get(unitId);
      if (!unit || fusionSuppressed(unit)) continue;
      const translated = Boolean(targetVariant(unit)?.text);
      const deadline = Number(unit._translationDeadline || 0);
      if (!translated && now < deadline) {
        waiting = true;
        break;
      }
      state.presentedFinals.add(unitId);
      state.presentingUnitId = unitId;
      renderUnit(unit, { paired: true });
      state.presentationTimer = setTimeout(() => {
        state.presentationTimer = null;
        state.presentingUnitId = null;
        pumpAlwaysTranslation();
      }, presentationDuration(unit));
      return;
    }

    // While waiting for a paired translation, a partial/original preview is
    // allowed. We never combine it with a translation from a different unit.
    renderLatestOriginal();
    if (waiting) state.sweepTimer = setTimeout(pumpAlwaysTranslation, 160);
  }

  function refreshPresentation() {
    if (layerMode("translation") === "always" && visible("translation")) {
      pumpAlwaysTranslation();
      return;
    }
    if (visible("translation") && layerMode("translation") === "peek") {
      // Peek deliberately uses the newest translated final and shows its paired
      // original, rather than attaching an older translation to a newer ASR cue.
      renderUnit(latestTranslatedFinal() || latestUnit(), { paired: true });
      return;
    }
    renderLatestOriginal();
  }

  function upsertUnit(incoming) {
    if (!incoming?.unit_id || incoming?.metadata?.active === false) return;
    const old = state.units.get(incoming.unit_id);
    if (old && Number(old.revision || 0) > Number(incoming.revision || 0)) return;
    const isNewFinal = incoming.stability === "final" && !state.finalOrder.includes(incoming.unit_id);
    const next = {
      ...old,
      ...incoming,
      translations: { ...(old?.translations || {}), ...(incoming.translations || {}) },
      _translationDeadline: old?._translationDeadline || (incoming.stability === "final" ? Date.now() + 6500 : null),
    };
    state.units.set(next.unit_id, next);
    if (isSpatialVisual(next)) {
      renderVisualUnit(next);
      return;
    }
    state.latestUnitId = next.unit_id;
    if (isNewFinal) state.finalOrder.push(next.unit_id);

    while (state.finalOrder.length > 160) {
      const removed = state.finalOrder.shift();
      if (removed !== state.latestUnitId && removed !== state.presentingUnitId) state.units.delete(removed);
      state.presentedFinals.delete(removed);
    }
    refreshPresentation();
  }

  function applyTranslation(event) {
    const unit = state.units.get(event.unit_id);
    if (!unit || Number(unit.revision || 0) !== Number(event.revision || 0)) return;
    unit.translations ||= {};
    unit.translations[event.target_language] = {
      target_language: event.target_language,
      ...(event.translation || {}),
    };
    state.units.set(unit.unit_id, unit);
    if (isSpatialVisual(unit)) renderVisualUnit(unit);
    else refreshPresentation();
  }


  function removeUnit(unitId) {
    if (!unitId) return;
    removeVisualUnit(unitId);
    state.units.delete(unitId);
    state.presentedFinals.delete(unitId);
    const index = state.finalOrder.indexOf(unitId);
    if (index >= 0) state.finalOrder.splice(index, 1);
    if (state.latestUnitId === unitId) {
      state.latestUnitId = state.finalOrder.at(-1) || null;
    }
    if (state.presentingUnitId === unitId) {
      state.presentingUnitId = null;
      clearTimeout(state.presentationTimer);
      state.presentationTimer = null;
    }
    refreshPresentation();
  }

  function resetUnits() {
    state.units.clear();
    state.finalOrder.length = 0;
    state.presentedFinals.clear();
    state.latestUnitId = null;
    state.presentingUnitId = null;
    clearTimeout(state.presentationTimer);
    clearTimeout(state.sweepTimer);
    clearTimeout(state.hideTimer);
    state.presentationTimer = null;
    state.sweepTimer = null;
    for (const node of state.visualNodes.values()) node.remove();
    state.visualNodes.clear();
    state.associations.clear();
    state.associationByUnit.clear();
    wrap.classList.add("hidden");
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message?.type === "mediabridge.overlay.config") {
      state.config = { ...state.config, ...(message.config || {}) };
      refreshPresentation();
      refreshVisualUnits();
      return;
    }
    if (message?.type === "mediabridge.overlay.peek") {
      const until = Date.now() + 3200;
      if (message.layer === "original") state.originalPeekUntil = until;
      if (message.layer === "translation") state.translationPeekUntil = until;
      refreshPresentation();
      refreshVisualUnits();
      setTimeout(() => { refreshPresentation(); refreshVisualUnits(); }, 3250);
      return;
    }
    if (message?.type === "mediabridge.overlay.status") {
      state.running = Boolean(message.running);
      status.textContent = message.error ? `MediaBridge: ${message.error}` : (state.running ? "MediaBridge · Media Text" : "");
      if (message.error) wrap.classList.remove("hidden");
      return;
    }
    if (message?.type === "mediabridge.overlay.stop") {
      state.running = false;
      resetUnits();
      return;
    }
    if (message?.type !== "mediabridge.overlay.event") return;
    const event = message.event || {};
    if (event.type === "media.text.upsert") upsertUnit(event.unit);
    else if (event.type === "media.text.remove") removeUnit(event.unit_id);
    else if (event.type === "media.translation") applyTranslation(event);
    else if (event.type === "media.association.upsert") applyAssociation(event.association);
    else if (event.type === "media.snapshot") {
      for (const unit of event.final_units || []) {
        if (unit?.origin_kind === "asr") upsertUnit(unit);
      }
      for (const unit of event.active_units || []) upsertUnit(unit);
      if (event.active_unit) upsertUnit(event.active_unit);
      for (const association of event.associations || []) applyAssociation(association);
    } else if (event.type === "language.timeline_reset") {
      resetUnits();
    } else if (event.type === "language.compute_offline") {
      status.textContent = "MediaBridge · compute offline, waiting for recovery";
    } else if (event.type === "language.compute_auth_error" || event.type === "language.compute_access_denied" || event.type === "language.error") {
      status.textContent = String(event.message || event.type);
    }
  });
})();
