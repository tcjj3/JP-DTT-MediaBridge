const OFFSCREEN_PATH = "offscreen.html";
const DEFAULT_CONFIG = {
  backendUrl: "http://127.0.0.1:5220",
  sourceMode: "auto",
  sourceLanguage: null,
  targetLanguage: "zh-Hans",
  originalVisibility: "always",
  translationVisibility: "peek",
  audioSpeechEnabled: true,
  subtitleTracksEnabled: true,
  domSubtitlesEnabled: false,
  corpusIndexMode: "session",
  interpretationEnabled: false,
  interpretationLanguage: "zh-Hans",
  interpretationPolicy: "stable_phrase",
  interpretationAdvisor: "builtin-heuristic-v1",
  interpretationShadowAdvisor: "builtin-trajectory-v1",
  interpretationAudioMode: "duck",
};

let runtimeState = {
  running: false,
  starting: false,
  tabId: null,
  sessionId: null,
  sourceLabel: null,
  error: null,
};

async function getConfig() {
  const stored = await chrome.storage.local.get(DEFAULT_CONFIG);
  return { ...DEFAULT_CONFIG, ...stored };
}

async function ensureOffscreenDocument() {
  const offscreenUrl = chrome.runtime.getURL(OFFSCREEN_PATH);
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
    documentUrls: [offscreenUrl],
  });
  if (contexts.length) return;
  await chrome.offscreen.createDocument({
    url: OFFSCREEN_PATH,
    reasons: ["USER_MEDIA"],
    justification: "Capture tab media audio, resample it, and stream PCM to MediaBridge.",
  });
}

async function injectOverlay(tabId) {
  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["content-overlay.js", "dom-subtitle-adapters.js", "subtitle-capture.js", "dom-subtitle-capture.js", "timeline-probe.js"],
  });
}

async function configureSubtitleCapture(tabId, enabled, resync = false) {
  await sendOverlay(tabId, {
    type: "mediabridge.subtitle.state",
    enabled: Boolean(enabled),
    resync: Boolean(resync),
  });
}

async function configureDomSubtitleCapture(tabId, enabled, resync = false) {
  await sendOverlay(tabId, {
    type: "mediabridge.dom-subtitle.state",
    enabled: Boolean(enabled),
    resync: Boolean(resync),
  });
}

async function configureTimelineProbe(tabId, enabled, resync = false) {
  await sendOverlay(tabId, {
    type: "mediabridge.timeline.state",
    enabled: Boolean(enabled),
    resync: Boolean(resync),
  });
}

function subtitlePipelineEnabled(config) {
  return config.subtitleTracksEnabled !== false || config.domSubtitlesEnabled === true;
}

async function configureTextExtractors(tabId, config, resync = false) {
  await configureSubtitleCapture(tabId, config.subtitleTracksEnabled !== false, resync);
  await configureDomSubtitleCapture(tabId, config.domSubtitlesEnabled === true, resync);
}

async function sendOverlay(tabId, message) {
  try {
    await chrome.tabs.sendMessage(tabId, message);
  } catch {
    // The page may be navigating or may not accept content scripts yet.
  }
}

async function startCapture(tabId) {
  if (runtimeState.starting) return runtimeState;
  if (runtimeState.running) await stopCapture();
  runtimeState = { ...runtimeState, starting: true, error: null };

  try {
    const tab = await chrome.tabs.get(tabId);
    await injectOverlay(tabId);
    await ensureOffscreenDocument();
    const config = await getConfig();
    if (!config.audioSpeechEnabled && !subtitlePipelineEnabled(config)) {
      throw new Error("Enable audio speech, native subtitle tracks, or DOM subtitles before starting MediaBridge");
    }
    const streamId = config.audioSpeechEnabled
      ? await chrome.tabCapture.getMediaStreamId({ targetTabId: tabId })
      : null;

    runtimeState = {
      running: false,
      starting: true,
      tabId,
      sessionId: null,
      sourceLabel: tab.title || tab.url || `tab-${tabId}`,
      error: null,
    };

    await sendOverlay(tabId, { type: "mediabridge.overlay.config", config });
    const response = await chrome.runtime.sendMessage({
      target: "offscreen",
      type: "mediabridge.capture.start",
      streamId,
      tabId,
      sourceLabel: runtimeState.sourceLabel,
      sourceUrl: tab.url || null,
      config,
    });
    if (!response?.ok) throw new Error(response?.error || "Offscreen capture failed to start");
    await configureTextExtractors(tabId, config, true);
    await configureTimelineProbe(tabId, config.audioSpeechEnabled !== false, true);
    return runtimeState;
  } catch (error) {
    runtimeState = {
      running: false,
      starting: false,
      tabId: null,
      sessionId: null,
      sourceLabel: null,
      error: String(error?.message || error),
    };
    throw error;
  }
}

async function stopCapture() {
  try {
    await chrome.runtime.sendMessage({ target: "offscreen", type: "mediabridge.capture.stop" });
  } catch {
    // Offscreen document may not exist yet.
  }
  const oldTab = runtimeState.tabId;
  runtimeState = { running: false, starting: false, tabId: null, sessionId: null, sourceLabel: null, error: null };
  if (oldTab != null) {
    await sendOverlay(oldTab, { type: "mediabridge.overlay.stop" });
    await configureSubtitleCapture(oldTab, false, true);
    await configureDomSubtitleCapture(oldTab, false, true);
    await configureTimelineProbe(oldTab, false, true);
  }
  return runtimeState;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.target === "offscreen") return false;

  if (message?.type === "mediabridge.ui.status") {
    sendResponse({ ok: true, state: runtimeState });
    return true;
  }

  if (message?.type === "mediabridge.ui.start") {
    (async () => {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab?.id) throw new Error("No active tab available");
      const state = await startCapture(tab.id);
      sendResponse({ ok: true, state });
    })().catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.ui.stop") {
    stopCapture()
      .then((state) => sendResponse({ ok: true, state }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.ui.config") {
    (async () => {
      await chrome.storage.local.set(message.config || {});
      const config = await getConfig();
      if (runtimeState.tabId != null) {
        await sendOverlay(runtimeState.tabId, { type: "mediabridge.overlay.config", config });
      }
      if (runtimeState.running || runtimeState.starting) {
        await chrome.runtime.sendMessage({ target: "offscreen", type: "mediabridge.capture.config", config });
        if (runtimeState.tabId != null) {
          await configureTextExtractors(runtimeState.tabId, config, true);
          await configureTimelineProbe(runtimeState.tabId, config.audioSpeechEnabled !== false, true);
        }
      }
      sendResponse({ ok: true, config });
    })().catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.ui.peek") {
    if (runtimeState.tabId != null) {
      sendOverlay(runtimeState.tabId, { type: "mediabridge.overlay.peek", layer: message.layer });
    }
    sendResponse({ ok: true });
    return true;
  }

  if (message?.type === "mediabridge.ui.save-practice") {
    chrome.runtime.sendMessage({ target: "offscreen", type: "mediabridge.practice.save-current" })
      .then((result) => sendResponse(result || { ok: false, error: "No response" }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.ui.promote-corpus") {
    chrome.runtime.sendMessage({ target: "offscreen", type: "mediabridge.corpus.promote-current" })
      .then((result) => sendResponse(result || { ok: false, error: "No response" }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.extractor.timeline.sample") {
    const tabId = sender?.tab?.id;
    if (!runtimeState.running || tabId == null || tabId !== runtimeState.tabId) {
      sendResponse({ ok: false, ignored: true });
      return true;
    }
    chrome.runtime.sendMessage({
      target: "offscreen",
      type: "mediabridge.timeline.sample",
      sample: message.sample || null,
    }).then((result) => sendResponse(result || { ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (["mediabridge.extractor.text.upsert", "mediabridge.extractor.text.remove", "mediabridge.subtitle.upsert", "mediabridge.subtitle.remove"].includes(message?.type)) {
    const tabId = sender?.tab?.id;
    if (!runtimeState.running || tabId == null || tabId !== runtimeState.tabId) {
      sendResponse({ ok: false, ignored: true });
      return true;
    }
    chrome.runtime.sendMessage({
      target: "offscreen",
      type: ["mediabridge.extractor.text.upsert", "mediabridge.subtitle.upsert"].includes(message.type) ? "mediabridge.text.upsert" : "mediabridge.text.remove",
      unit: message.unit || null,
      unitId: message.unitId || null,
    }).then((result) => sendResponse(result || { ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
    return true;
  }

  if (message?.type === "mediabridge.offscreen.status") {
    runtimeState = {
      ...runtimeState,
      running: Boolean(message.running),
      starting: false,
      sessionId: message.sessionId || null,
      error: message.error || null,
    };
    if (runtimeState.tabId != null) {
      sendOverlay(runtimeState.tabId, {
        type: "mediabridge.overlay.status",
        running: runtimeState.running,
        error: runtimeState.error,
      });
    }
    sendResponse({ ok: true });
    return true;
  }

  if (message?.type === "mediabridge.offscreen.event") {
    const tabId = Number(message.tabId ?? runtimeState.tabId);
    if (Number.isInteger(tabId)) {
      sendOverlay(tabId, { type: "mediabridge.overlay.event", event: message.event });
    }
    sendResponse({ ok: true });
    return true;
  }

  return false;
});

chrome.commands.onCommand.addListener(async (command) => {
  if (runtimeState.tabId == null) return;
  if (command === "peek-original") {
    await sendOverlay(runtimeState.tabId, { type: "mediabridge.overlay.peek", layer: "original" });
  } else if (command === "peek-translation") {
    await sendOverlay(runtimeState.tabId, { type: "mediabridge.overlay.peek", layer: "translation" });
  }
});


chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (tabId !== runtimeState.tabId || changeInfo.status !== "complete") return;
  (async () => {
    const config = await getConfig();
    await injectOverlay(tabId);
    await sendOverlay(tabId, { type: "mediabridge.overlay.config", config });
    await sendOverlay(tabId, {
      type: "mediabridge.overlay.status",
      running: runtimeState.running,
      error: runtimeState.error,
    });
    if (runtimeState.running) {
      await configureTextExtractors(tabId, config, true);
      await configureTimelineProbe(tabId, config.audioSpeechEnabled !== false, true);
    }
  })().catch(() => {});
});

chrome.tabs.onRemoved.addListener((tabId) => {
  if (tabId === runtimeState.tabId) stopCapture().catch(() => {});
});

chrome.tabCapture.onStatusChanged.addListener((info) => {
  if (runtimeState.tabId !== info.tabId) return;
  if (info.status === "stopped" || info.status === "error") {
    stopCapture().catch(() => {});
  }
});
