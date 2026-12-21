let capture = null;
let config = null;

function normalizeBackendUrl(value) {
  const url = new URL(String(value || "http://127.0.0.1:5220"));
  if (!/^https?:$/.test(url.protocol)) throw new Error("MediaBridge backend must use http:// or https://");
  return url.origin;
}

function websocketUrl(base, path) {
  const url = new URL(path, `${base}/`);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

function subtitlePipelineEnabled(cfg) {
  return cfg.subtitleTracksEnabled !== false || cfg.domSubtitlesEnabled === true;
}

function languageFingerprint(cfg) {
  return JSON.stringify({
    backendUrl: normalizeBackendUrl(cfg.backendUrl),
    sourceMode: cfg.sourceMode || "auto",
    targetLanguage: cfg.targetLanguage || "zh-Hans",
    audioSpeechEnabled: cfg.audioSpeechEnabled !== false,
    subtitlePipelineEnabled: subtitlePipelineEnabled(cfg),
    corpusIndexMode: cfg.corpusIndexMode || "session",
    interpretationEnabled: cfg.interpretationEnabled === true,
    interpretationLanguage: cfg.interpretationLanguage || cfg.targetLanguage || "zh-Hans",
    interpretationPolicy: cfg.interpretationPolicy || "stable_phrase",
    interpretationAdvisor: cfg.interpretationAdvisor || "builtin-heuristic-v1",
    interpretationShadowAdvisor: cfg.interpretationShadowAdvisor || "",
    interpretationAudioMode: cfg.interpretationAudioMode || "duck",
  });
}

async function notifyStatus(running, error = null, sessionId = null) {
  await chrome.runtime.sendMessage({
    type: "mediabridge.offscreen.status",
    running,
    error,
    sessionId,
  }).catch(() => {});
}

async function forwardEvent(tabId, event) {
  await chrome.runtime.sendMessage({
    type: "mediabridge.offscreen.event",
    tabId,
    event,
  }).catch(() => {});
}

function observePracticeCandidate(current, payload) {
  if (!current || !payload) return;
  if (payload.type === "media.snapshot") {
    current.practiceAssociations = new Map();
    for (const group of payload.associations || []) {
      if (group?.association_id) current.practiceAssociations.set(group.association_id, group);
    }
    const active = payload.active_unit || (payload.active_units || []).at(-1) || null;
    if (active?.unit_id) current.latestPracticeUnitId = active.unit_id;
  } else if (payload.type === "media.text.upsert") {
    const unit = payload.unit;
    if (unit?.unit_id && unit?.metadata?.active !== false) current.latestPracticeUnitId = unit.unit_id;
  } else if (payload.type === "media.association.upsert") {
    const group = payload.association;
    if (group?.association_id) {
      current.practiceAssociations ||= new Map();
      current.practiceAssociations.set(group.association_id, group);
    }
  }
}

function practiceCandidate(current) {
  const unitId = current?.latestPracticeUnitId || null;
  if (!unitId) return null;
  for (const group of current.practiceAssociations?.values?.() || []) {
    if ((group.member_unit_ids || []).includes(unitId)) {
      return { unitId, associationId: group.association_id };
    }
  }
  return { unitId, associationId: null };
}

async function saveCurrentPractice() {
  const current = capture;
  if (!current?.sessionId || !current?.backendUrl) throw new Error("No active MediaBridge session");
  const candidate = practiceCandidate(current);
  if (!candidate) throw new Error("No active media text is available to save yet");
  const payload = {
    session_id: current.sessionId,
    context_before: 1,
    context_after: 1,
    tags: ["browser-capture"],
  };
  if (candidate.associationId) payload.association_id = candidate.associationId;
  else payload.unit_id = candidate.unitId;
  const response = await fetch(`${current.backendUrl}/api/v1/practice/items`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Practice save HTTP ${response.status}`);
  return body;
}

async function promoteCurrentCorpus() {
  const current = capture;
  if (!current?.sessionId || !current?.backendUrl) throw new Error("No active MediaBridge session");
  const candidate = practiceCandidate(current);
  if (!candidate) throw new Error("No final media text is available to promote yet");
  const payload = { session_id: current.sessionId };
  if (candidate.associationId) payload.association_id = candidate.associationId;
  else payload.unit_id = candidate.unitId;
  const response = await fetch(`${current.backendUrl}/api/v1/corpus/promote`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Corpus promote HTTP ${response.status}`);
  return body;
}

async function deleteSession(backendUrl, sessionId) {
  if (!backendUrl || !sessionId) return;
  await fetch(`${backendUrl}/api/v1/media/sessions/${sessionId}`, {
    method: "DELETE",
    keepalive: true,
  }).catch(() => {});
}

async function createMediaSession(backendUrl, tabId, sourceLabel, sourceUrl, cfg) {
  const sourceMode = cfg.sourceMode || "auto";
  const fixed = !["auto", "auto_lock"].includes(sourceMode);
  const response = await fetch(`${backendUrl}/api/v1/media/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source: {
        kind: "browser_tab",
        id: sourceUrl || `chrome-tab-${tabId}`,
        label: sourceLabel || sourceUrl || `Chrome tab ${tabId}`,
        metadata: { url: sourceUrl || null, tab_id: tabId },
        index_mode: cfg.corpusIndexMode || "session",
      },
      languages: {
        source_mode: fixed ? "fixed" : sourceMode,
        source_language: fixed ? sourceMode : null,
        targets: [...new Set([
          cfg.targetLanguage || "zh-Hans",
          ...(cfg.interpretationEnabled === true ? [cfg.interpretationLanguage || cfg.targetLanguage || "zh-Hans"] : []),
        ])],
      },
      pipelines: {
        audio_speech: cfg.audioSpeechEnabled !== false,
        subtitle_tracks: subtitlePipelineEnabled(cfg),
        visual_text: false,
      },
    }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Media session HTTP ${response.status}`);
  return body;
}

function closeSockets(current) {
  try { current?.audioSocket?.close(); } catch {}
  try { current?.eventsSocket?.close(); } catch {}
  if (current) {
    current.audioSocket = null;
    current.eventsSocket = null;
    current.pendingAudio = [];
    current.pendingBytes = 0;
  }
}

function sendAudioFrame(current, socket, frame) {
  socket.send(frame);
  current.backendCaptureSamples += Math.floor(frame.byteLength / 2);
  current.lastAudioSendWallMs = Date.now();
}


function browserSpeechLanguage(language) {
  const value = String(language || "").trim();
  if (/^zh-hans/i.test(value)) return "zh-CN";
  if (/^zh-hant/i.test(value)) return "zh-TW";
  if (/^ja(?:-|$)/i.test(value)) return "ja-JP";
  if (/^ko(?:-|$)/i.test(value)) return "ko-KR";
  if (/^en(?:-|$)/i.test(value)) return "en-US";
  return value || "en-US";
}

async function acknowledgeRealtimeSpeech(current, commit, state, error = null) {
  if (!current?.backendUrl || !current?.sessionId || !commit?.commit_id) return;
  await fetch(`${current.backendUrl}/api/v1/interpretation/sessions/${encodeURIComponent(current.sessionId)}/ack`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ commit_id: commit.commit_id, state, error }),
  }).catch(() => {});
}

function setOriginalGain(current, commit, speaking) {
  if (!current?.originalGain || !current?.audioContext) return;
  const mode = commit?.audio_routing?.original_audio_mode || "duck";
  let target = 1;
  if (speaking && mode === "mute") target = 0;
  else if (speaking && mode === "duck") target = Math.max(0, Math.min(1, Number(commit?.audio_routing?.ducking_gain ?? 0.18)));
  const now = current.audioContext.currentTime;
  current.originalGain.gain.cancelScheduledValues(now);
  current.originalGain.gain.setTargetAtTime(target, now, speaking ? 0.035 : 0.08);
}

function resetRealtimeSpeech(current) {
  if (!current) return;
  current.realtimeSpeechQueue = [];
  current.activeRealtimeSpeechAudio?.pause?.();
  current.activeRealtimeSpeechAudio = null;
  try { globalThis.speechSynthesis?.cancel?.(); } catch {}
  current.realtimeSpeechPlaying = false;
  setOriginalGain(current, null, false);
}

function speakBrowserRealtime(commit) {
  return new Promise((resolve, reject) => {
    if (!("speechSynthesis" in globalThis) || typeof SpeechSynthesisUtterance === "undefined") {
      reject(new Error("offscreen speechSynthesis unavailable"));
      return;
    }
    const utterance = new SpeechSynthesisUtterance(String(commit.text || ""));
    utterance.lang = browserSpeechLanguage(commit.language);
    utterance.rate = Number(commit.speech?.speed || 1);
    const voices = globalThis.speechSynthesis.getVoices?.() || [];
    const requested = String(commit.speech?.voice || "").trim();
    if (requested) utterance.voice = voices.find((voice) => voice.name === requested) || null;
    if (!utterance.voice) {
      const exact = voices.find((voice) => String(voice.lang || "").toLowerCase() === utterance.lang.toLowerCase());
      const base = utterance.lang.split("-")[0].toLowerCase();
      utterance.voice = exact || voices.find((voice) => String(voice.lang || "").toLowerCase().startsWith(base)) || null;
    }
    utterance.onend = resolve;
    utterance.onerror = (event) => reject(new Error(event.error || "speechSynthesis failed"));
    globalThis.speechSynthesis.speak(utterance);
  });
}

async function playRealtimeCommit(current, commit) {
  await acknowledgeRealtimeSpeech(current, commit, "started");
  setOriginalGain(current, commit, true);
  try {
    if (commit.speech?.server_speech_available) {
      try {
        const response = await fetch(`${current.backendUrl}${commit.speech.synthesize_url || "/api/v1/speech/synthesize"}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text: commit.text,
            language: commit.language,
            provider_id: commit.speech.provider_id || null,
            voice: commit.speech.voice || null,
            speed: Number(commit.speech.speed || 1),
            response_format: commit.speech.response_format || "mp3",
          }),
        });
        if (!response.ok) throw new Error(`TTS HTTP ${response.status}`);
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        current.activeRealtimeSpeechAudio = audio;
        await new Promise((resolve, reject) => {
          audio.addEventListener("ended", resolve, { once: true });
          audio.addEventListener("error", () => reject(new Error("TTS audio playback failed")), { once: true });
          audio.play().catch(reject);
        });
        URL.revokeObjectURL(url);
        if (current.activeRealtimeSpeechAudio === audio) current.activeRealtimeSpeechAudio = null;
      } catch {
        await speakBrowserRealtime(commit);
      }
    } else {
      await speakBrowserRealtime(commit);
    }
    await acknowledgeRealtimeSpeech(current, commit, "ended");
  } catch (error) {
    await acknowledgeRealtimeSpeech(current, commit, "failed", String(error?.message || error));
  } finally {
    setOriginalGain(current, commit, false);
  }
}

function enqueueRealtimeSpeech(current, commit) {
  if (!current || !commit || config?.interpretationEnabled !== true) return;
  current.realtimeSpeechQueue ||= [];
  current.realtimeSpeechQueue.push(commit);
  while (current.realtimeSpeechQueue.length > 8) {
    const dropped = current.realtimeSpeechQueue.shift();
    acknowledgeRealtimeSpeech(current, dropped, "dropped", "client_queue_overflow");
  }
  if (current.realtimeSpeechPlaying) return;
  current.realtimeSpeechPlaying = true;
  (async () => {
    try {
      while (capture === current && current.realtimeSpeechQueue.length && config?.interpretationEnabled === true) {
        await playRealtimeCommit(current, current.realtimeSpeechQueue.shift());
      }
    } finally {
      current.realtimeSpeechPlaying = false;
      setOriginalGain(current, null, false);
    }
  })();
}

function bindSessionSockets(current, session) {
  current.pendingAudio ||= [];
  current.pendingBytes ||= 0;
  if (session.audio_websocket_url) {
    const audioSocket = new WebSocket(websocketUrl(current.backendUrl, session.audio_websocket_url));
    audioSocket.binaryType = "arraybuffer";
    current.audioSocket = audioSocket;

    audioSocket.onopen = () => {
      if (current !== capture || audioSocket !== current.audioSocket) return;
      for (const frame of current.pendingAudio.splice(0)) sendAudioFrame(current, audioSocket, frame);
      current.pendingBytes = 0;
    };

    audioSocket.onmessage = (event) => {
      if (current !== capture || audioSocket !== current.audioSocket) return;
      try {
        const payload = JSON.parse(event.data);
        if (payload.type === "media.audio.backpressure" && payload.dropped) {
          current.backendCaptureSamples = Math.max(0, current.backendCaptureSamples - Math.floor(Number(payload.dropped_bytes || 0) / 2));
        }
      } catch {}
    };

    audioSocket.onerror = () => {
      if (current === capture) notifyStatus(true, "Audio ingest WebSocket error", current.sessionId);
    };
  } else {
    current.audioSocket = null;
    current.pendingAudio = [];
    current.pendingBytes = 0;
  }

  const eventsSocket = new WebSocket(websocketUrl(current.backendUrl, session.events_websocket_url));
  current.eventsSocket = eventsSocket;
  eventsSocket.onmessage = (event) => {
    if (current !== capture || eventsSocket !== current.eventsSocket) return;
    try {
      const payload = JSON.parse(event.data);
      observePracticeCandidate(current, payload);
      if (payload.type === "media.speech.commit") enqueueRealtimeSpeech(current, payload.commit);
      else if (payload.type === "media.speech.reset") resetRealtimeSpeech(current);
      if (
        payload.type === "media.ready" ||
        payload.type === "media.snapshot" ||
        payload.type === "media.text.upsert" ||
        payload.type === "media.text.remove" ||
        payload.type === "media.translation" ||
        payload.type === "media.translation_unavailable" ||
        payload.type === "media.association.upsert" ||
        payload.type === "media.timeline.calibration" ||
        payload.type === "media.speech.commit" ||
        payload.type === "media.speech.dropped" ||
        payload.type === "media.speech.reset" ||
        payload.type === "media.speech.divergence" ||
        payload.type === "language.timeline_reset" ||
        payload.type === "language.compute_offline" ||
        payload.type === "language.compute_auth_error" ||
        payload.type === "language.compute_access_denied" ||
        payload.type === "language.error"
      ) {
        forwardEvent(current.tabId, payload);
      }
    } catch {}
  };
  eventsSocket.onerror = () => {
    if (current === capture) notifyStatus(true, "Event WebSocket error", current.sessionId);
  };
}

async function bindBackendSession(current, cfg) {
  const oldBackend = current.backendUrl;
  const oldSession = current.sessionId;
  const backendUrl = normalizeBackendUrl(cfg.backendUrl);
  const session = await createMediaSession(
    backendUrl,
    current.tabId,
    current.sourceLabel,
    current.sourceUrl,
    cfg,
  );

  closeSockets(current);
  current.backendUrl = backendUrl;
  current.sessionId = session.session_id;
  current.textIngestUrl = session.text_ingest_url ? new URL(session.text_ingest_url, `${backendUrl}/`).toString() : null;
  current.timelineIngestUrl = session.timeline_ingest_url ? new URL(session.timeline_ingest_url, `${backendUrl}/`).toString() : null;
  current.backendCaptureSamples = 0;
  current.lastAudioSendWallMs = null;
  current.languageFingerprint = languageFingerprint(cfg);
  if (cfg.interpretationEnabled === true) {
    const response = await fetch(`${backendUrl}/api/v1/interpretation/sessions/${encodeURIComponent(current.sessionId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: true,
        target_language: cfg.interpretationLanguage || cfg.targetLanguage || "zh-Hans",
        commit_policy: cfg.interpretationPolicy || "stable_phrase",
        semantic_advisor_id: cfg.interpretationAdvisor || "builtin-heuristic-v1",
        semantic_advisor_min_score: 0.72,
        semantic_shadow_advisor_ids: (cfg.interpretationShadowAdvisor && cfg.interpretationShadowAdvisor !== cfg.interpretationAdvisor) ? [cfg.interpretationShadowAdvisor] : [],
        semantic_shadow_min_score: 0.72,
        commit_delay_ms: 220,
        max_lag_ms: 8000,
        queue_max: 8,
        overflow_policy: "drop_oldest",
        original_audio_mode: cfg.interpretationAudioMode || "duck",
        ducking_gain: 0.18,
        speed: 1.0,
        response_format: "mp3",
      }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Interpretation HTTP ${response.status}`);
  }
  bindSessionSockets(current, session);
  await deleteSession(oldBackend, oldSession);
  await notifyStatus(true, null, current.sessionId);
}

async function closeCapture({ deleteBackendSession = true } = {}) {
  const old = capture;
  capture = null;
  if (!old) return;

  resetRealtimeSpeech(old);
  closeSockets(old);
  try { old.processor?.disconnect(); } catch {}
  try { old.source?.disconnect(); } catch {}
  try { old.originalGain?.disconnect(); } catch {}
  try { old.stream?.getTracks().forEach((track) => track.stop()); } catch {}
  try { await old.audioContext?.close(); } catch {}

  if (deleteBackendSession) await deleteSession(old.backendUrl, old.sessionId);
}

async function startCapture(message) {
  await closeCapture();
  config = message.config || {};
  const audioEnabled = config.audioSpeechEnabled !== false;
  const subtitleEnabled = subtitlePipelineEnabled(config);
  if (!audioEnabled && !subtitleEnabled) throw new Error("No MediaBridge input pipeline is enabled");

  let stream = null;
  let audioContext = null;
  let source = null;
  let processor = null;
  let originalGain = null;

  if (audioEnabled) {
    if (!message.streamId) throw new Error("Tab audio capture stream id is missing");
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        mandatory: {
          chromeMediaSource: "tab",
          chromeMediaSourceId: message.streamId,
        },
      },
      video: false,
    });

    audioContext = new AudioContext();
    await audioContext.audioWorklet.addModule("pcm-worklet.js");
    source = audioContext.createMediaStreamSource(stream);
    processor = new AudioWorkletNode(audioContext, "mediabridge-pcm", {
      numberOfInputs: 1,
      numberOfOutputs: 0,
    });
    originalGain = audioContext.createGain();
    originalGain.gain.value = 1;

    // Tab capture suppresses ordinary tab playback. Route the captured source
    // through a GainNode so realtime interpretation can duck/mute only the
    // original programme audio while keeping the ASR tap untouched.
    source.connect(originalGain);
    originalGain.connect(audioContext.destination);
    source.connect(processor);
  }

  const current = {
    tabId: message.tabId,
    sourceLabel: message.sourceLabel,
    sourceUrl: message.sourceUrl,
    backendUrl: null,
    sessionId: null,
    textIngestUrl: null,
    timelineIngestUrl: null,
    languageFingerprint: null,
    stream,
    audioContext,
    source,
    processor,
    originalGain,
    audioSocket: null,
    eventsSocket: null,
    pendingAudio: [],
    pendingBytes: 0,
    backendCaptureSamples: 0,
    lastAudioSendWallMs: null,
    latestPracticeUnitId: null,
    practiceAssociations: new Map(),
    realtimeSpeechQueue: [],
    realtimeSpeechPlaying: false,
    activeRealtimeSpeechAudio: null,
  };
  capture = current;

  if (processor) {
    const maxPendingBytes = 16000 * 2 * 2; // approximately two seconds of PCM16
    processor.port.onmessage = (event) => {
      if (capture !== current) return;
      const frame = event.data;
      if (!(frame instanceof ArrayBuffer)) return;
      const socket = current.audioSocket;
      if (socket?.readyState === WebSocket.OPEN) {
        sendAudioFrame(current, socket, frame);
        return;
      }
      if (socket && socket.readyState !== WebSocket.CONNECTING) return;
      current.pendingAudio.push(frame);
      current.pendingBytes += frame.byteLength;
      while (current.pendingBytes > maxPendingBytes && current.pendingAudio.length) {
        const dropped = current.pendingAudio.shift();
        current.pendingBytes -= dropped.byteLength;
      }
    };
  }

  const stopFromTrack = () => {
    if (capture !== current) return;
    closeCapture().finally(() => notifyStatus(false, null, null));
  };
  stream?.getTracks().forEach((track) => track.addEventListener("ended", stopFromTrack, { once: true }));

  await bindBackendSession(current, config);
  if (audioContext) await audioContext.resume();
}

async function ingestTimelineSample(sample) {
  const current = capture;
  if (!current?.sessionId || !current.timelineIngestUrl || !sample) return { ok: false, ignored: true };
  const socket = current.audioSocket;
  if (!socket || socket.readyState !== WebSocket.OPEN || current.pendingAudio.length || socket.bufferedAmount > 65536) {
    return { ok: false, ignored: true, reason: "audio_clock_not_ready" };
  }
  const observedWallMs = Number(sample.observed_wall_ms);
  const nowWallMs = Date.now();
  const captureNowMs = current.backendCaptureSamples * 1000 / 16000;
  const relayLagMs = Number.isFinite(observedWallMs)
    ? Math.max(0, Math.min(750, nowWallMs - observedWallMs))
    : 0;
  const captureAtObservationMs = Math.max(0, captureNowMs - relayLagMs);
  const response = await fetch(current.timelineIngestUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_domain: "capture",
      source_ms: captureAtObservationMs,
      target_domain: "media",
      target_ms: Number(sample.media_ms),
      observed_wall_ms: Number.isFinite(observedWallMs) ? observedWallMs : nowWallMs,
      playback_rate: Number(sample.playback_rate || 1),
      discontinuity_hint: Boolean(sample.discontinuity_hint),
      metadata: {
        extractor: "browser_timeline_probe",
        relay_lag_ms: relayLagMs,
        ...(sample.metadata || {}),
      },
    }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Timeline ingest HTTP ${response.status}`);
  return { ok: true, body };
}

async function ingestTextUnit(unit) {
  const current = capture;
  if (!current?.sessionId || !current.textIngestUrl) throw new Error("Subtitle text ingest is not enabled for the current session");
  const response = await fetch(current.textIngestUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(unit),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok && response.status !== 409) {
    throw new Error(body.detail || `Text ingest HTTP ${response.status}`);
  }
  return body;
}

async function removeTextUnit(unitId) {
  const current = capture;
  if (!current?.sessionId || !current.textIngestUrl || !unitId) return { ok: false, ignored: true };
  const response = await fetch(`${current.textIngestUrl}/${encodeURIComponent(unitId)}`, {
    method: "DELETE",
  });
  if (!response.ok && response.status !== 404) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Text remove HTTP ${response.status}`);
  }
  return { ok: true };
}

async function applyConfig(next) {
  const previous = config || {};
  config = { ...previous, ...(next || {}) };
  if (!capture) return;
  const previousFingerprint = languageFingerprint(previous);
  const nextFingerprint = languageFingerprint(config);
  if (previousFingerprint !== nextFingerprint) {
    await bindBackendSession(capture, config);
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.target !== "offscreen") return false;

  if (message.type === "mediabridge.capture.start") {
    startCapture(message)
      .then(() => sendResponse({ ok: true, sessionId: capture?.sessionId || null }))
      .catch(async (error) => {
        await closeCapture();
        const text = String(error?.message || error);
        await notifyStatus(false, text, null);
        sendResponse({ ok: false, error: text });
      });
    return true;
  }

  if (message.type === "mediabridge.capture.stop") {
    closeCapture()
      .then(async () => {
        await notifyStatus(false, null, null);
        sendResponse({ ok: true });
      })
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === "mediabridge.capture.config") {
    applyConfig(message.config)
      .then(() => sendResponse({ ok: true, sessionId: capture?.sessionId || null }))
      .catch(async (error) => {
        const text = String(error?.message || error);
        await notifyStatus(Boolean(capture), text, capture?.sessionId || null);
        sendResponse({ ok: false, error: text });
      });
    return true;
  }

  if (message.type === "mediabridge.timeline.sample") {
    ingestTimelineSample(message.sample || null)
      .then((body) => sendResponse(body || { ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === "mediabridge.text.upsert") {
    ingestTextUnit(message.unit || {})
      .then((body) => sendResponse({ ok: true, body }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === "mediabridge.text.remove") {
    removeTextUnit(message.unitId)
      .then((body) => sendResponse(body || { ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === "mediabridge.practice.save-current") {
    saveCurrentPractice()
      .then((body) => sendResponse({ ok: true, body }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message.type === "mediabridge.corpus.promote-current") {
    promoteCurrentCorpus()
      .then((body) => sendResponse({ ok: true, body }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  return false;
});
