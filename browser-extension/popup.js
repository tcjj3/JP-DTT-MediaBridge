const DEFAULT_CONFIG = {
  backendUrl: "http://127.0.0.1:5220",
  sourceMode: "auto",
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

const el = (id) => document.getElementById(id);
const status = el("status");
const backendUrl = el("backend-url");
const sourceLanguage = el("source-language");
const targetLanguage = el("target-language");
const originalVisibility = el("original-visibility");
const translationVisibility = el("translation-visibility");
const audioSpeechEnabled = el("audio-speech-enabled");
const subtitleTracksEnabled = el("subtitle-tracks-enabled");
const domSubtitlesEnabled = el("dom-subtitles-enabled");
const corpusIndexMode = el("corpus-index-mode");
const interpretationEnabled = el("interpretation-enabled");
const interpretationLanguage = el("interpretation-language");
const interpretationPolicy = el("interpretation-policy");
const interpretationAdvisor = el("interpretation-advisor");
const interpretationShadowAdvisor = el("interpretation-shadow-advisor");
const interpretationAudioMode = el("interpretation-audio-mode");

function configFromForm() {
  return {
    backendUrl: backendUrl.value.trim(),
    sourceMode: sourceLanguage.value,
    sourceLanguage: ["auto", "auto_lock"].includes(sourceLanguage.value) ? null : sourceLanguage.value,
    targetLanguage: targetLanguage.value,
    originalVisibility: originalVisibility.value,
    translationVisibility: translationVisibility.value,
    audioSpeechEnabled: audioSpeechEnabled.checked,
    subtitleTracksEnabled: subtitleTracksEnabled.checked,
    domSubtitlesEnabled: domSubtitlesEnabled.checked,
    corpusIndexMode: corpusIndexMode.value,
    interpretationEnabled: interpretationEnabled.checked,
    interpretationLanguage: interpretationLanguage.value,
    interpretationPolicy: interpretationPolicy.value,
    interpretationAdvisor: interpretationAdvisor.value.trim() || "builtin-heuristic-v1",
    interpretationShadowAdvisor: interpretationShadowAdvisor.value.trim(),
    interpretationAudioMode: interpretationAudioMode.value,
  };
}

function permissionPattern(value) {
  const url = new URL(value);
  if (!/^https?:$/.test(url.protocol)) throw new Error("后端地址必须是 http:// 或 https://");
  return `${url.protocol}//${url.host}/*`;
}

async function saveConfig() {
  const cfg = configFromForm();
  await chrome.storage.local.set(cfg);
  await chrome.runtime.sendMessage({ type: "mediabridge.ui.config", config: cfg });
  return cfg;
}

async function refreshStatus() {
  const result = await chrome.runtime.sendMessage({ type: "mediabridge.ui.status" });
  const state = result?.state || {};
  if (state.error) status.textContent = `错误：${state.error}`;
  else if (state.starting) status.textContent = "正在连接 MediaBridge…";
  else if (state.running) status.textContent = `正在捕获：${state.sourceLabel || "当前标签页"}`;
  else status.textContent = "未捕获";
  el("start").disabled = Boolean(state.starting);
  el("stop").disabled = !state.running && !state.starting;
}

async function init() {
  const cfg = { ...DEFAULT_CONFIG, ...(await chrome.storage.local.get(DEFAULT_CONFIG)) };
  backendUrl.value = cfg.backendUrl;
  sourceLanguage.value = cfg.sourceMode || "auto";
  targetLanguage.value = cfg.targetLanguage || "zh-Hans";
  originalVisibility.value = cfg.originalVisibility || "always";
  translationVisibility.value = cfg.translationVisibility || "peek";
  audioSpeechEnabled.checked = cfg.audioSpeechEnabled !== false;
  subtitleTracksEnabled.checked = cfg.subtitleTracksEnabled !== false;
  domSubtitlesEnabled.checked = cfg.domSubtitlesEnabled === true;
  corpusIndexMode.value = cfg.corpusIndexMode || "session";
  interpretationEnabled.checked = cfg.interpretationEnabled === true;
  interpretationLanguage.value = cfg.interpretationLanguage || cfg.targetLanguage || "zh-Hans";
  interpretationPolicy.value = cfg.interpretationPolicy || "stable_phrase";
  interpretationAdvisor.value = cfg.interpretationAdvisor || "builtin-heuristic-v1";
  interpretationShadowAdvisor.value = cfg.interpretationShadowAdvisor || "builtin-trajectory-v1";
  interpretationAudioMode.value = cfg.interpretationAudioMode || "duck";
  await refreshStatus();
}

for (const control of [backendUrl, sourceLanguage, targetLanguage, originalVisibility, translationVisibility, audioSpeechEnabled, subtitleTracksEnabled, domSubtitlesEnabled, corpusIndexMode, interpretationEnabled, interpretationLanguage, interpretationPolicy, interpretationAdvisor, interpretationShadowAdvisor, interpretationAudioMode]) {
  control.addEventListener("change", () => saveConfig().catch((e) => { status.textContent = `设置失败：${e.message}`; }));
}

el("start").addEventListener("click", async () => {
  try {
    const cfg = await saveConfig();
    const granted = await chrome.permissions.request({ origins: [permissionPattern(cfg.backendUrl)] });
    if (!granted) throw new Error("未授予访问 MediaBridge 后端的权限");
    status.textContent = "正在启动标签页捕获…";
    const result = await chrome.runtime.sendMessage({ type: "mediabridge.ui.start" });
    if (!result?.ok) throw new Error(result?.error || "启动失败");
    await refreshStatus();
  } catch (error) {
    status.textContent = `错误：${error.message}`;
  }
});

el("stop").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "mediabridge.ui.stop" });
  await refreshStatus();
});

el("save-practice").addEventListener("click", async () => {
  try {
    const result = await chrome.runtime.sendMessage({ type: "mediabridge.ui.save-practice" });
    if (!result?.ok) throw new Error(result?.error || "保存失败");
    const item = result?.body?.item || {};
    status.textContent = `已保存练习：${item.title || item.practice_id || "当前内容"}`;
  } catch (error) {
    status.textContent = `保存失败：${error.message}`;
  }
});

el("promote-corpus").addEventListener("click", async () => {
  try {
    const result = await chrome.runtime.sendMessage({ type: "mediabridge.ui.promote-corpus" });
    if (!result?.ok) throw new Error(result?.error || "永久保存失败");
    const record = result?.body?.record || {};
    status.textContent = `已永久保存语料：${record.record_id || "当前内容"}`;
  } catch (error) {
    status.textContent = `永久保存失败：${error.message}`;
  }
});

el("peek-original").addEventListener("click", () => chrome.runtime.sendMessage({ type: "mediabridge.ui.peek", layer: "original" }));
el("peek-translation").addEventListener("click", () => chrome.runtime.sendMessage({ type: "mediabridge.ui.peek", layer: "translation" }));

init().catch((error) => { status.textContent = `初始化失败：${error.message}`; });
