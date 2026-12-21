const video = document.querySelector("#video");
const pauseResumeButton = document.querySelector("#pause-resume");
const goLiveButton = document.querySelector("#go-live");
const stopButton = document.querySelector("#stop");
const placeholder = document.querySelector("#placeholder");
const livePill = document.querySelector("#live-pill");
const languageEnabled = document.querySelector("#language-enabled");
const audioPipelineEnabled = document.querySelector("#audio-pipeline-enabled");
const subtitlePipelineEnabled = document.querySelector("#subtitle-pipeline-enabled");
const sourceLanguageSelect = document.querySelector("#source-language");
const targetLanguageSelect = document.querySelector("#target-language");
const originalVisibilitySelect = document.querySelector("#original-visibility");
const translationVisibilitySelect = document.querySelector("#translation-visibility");
const peekOriginalButton = document.querySelector("#peek-original");
const peekTranslationButton = document.querySelector("#peek-translation");
const interpretationEnabled = document.querySelector("#interpretation-enabled");
const interpretationLanguage = document.querySelector("#interpretation-language");
const interpretationPolicy = document.querySelector("#interpretation-policy");
const interpretationAdvisor = document.querySelector("#interpretation-advisor");
const interpretationShadowAdvisor = document.querySelector("#interpretation-shadow-advisor");
const interpretationAudioMode = document.querySelector("#interpretation-audio-mode");
const corpusIndexMode = document.querySelector("#corpus-index-mode");
const interpretationShadowReportButton = document.querySelector("#interpretation-shadow-report");
const interpretationShadowSummary = document.querySelector("#interpretation-shadow-summary");
const openLocalButton = document.querySelector("#open-local");
const localFileInput = document.querySelector("#local-file");
const openSubtitleButton = document.querySelector("#open-subtitle");
const subtitleFileInput = document.querySelector("#subtitle-file");
const subtitleSourceNote = document.querySelector("#subtitle-source-note");
const clearCaptionsButton = document.querySelector("#clear-captions");
const captionOverlay = document.querySelector("#caption-overlay");
const captionLanguage = document.querySelector("#caption-language");
const captionOriginal = document.querySelector("#caption-original");
const captionTranslation = document.querySelector("#caption-translation");
const savePracticeButton = document.querySelector("#save-practice");
const practiceCurrentButton = document.querySelector("#practice-current");
const refreshPracticeButton = document.querySelector("#refresh-practice");
const practiceReviewQueueButton = document.querySelector("#practice-review-queue");
const resumeFromPracticeButton = document.querySelector("#resume-from-practice");
const practiceStatus = document.querySelector("#practice-status");
const practiceList = document.querySelector("#practice-list");
const practiceRunner = document.querySelector("#practice-runner");
const practiceRunnerTitle = document.querySelector("#practice-runner-title");
const practiceRunnerClose = document.querySelector("#practice-runner-close");
const practiceRecipeSelect = document.querySelector("#practice-recipe");
const practicePromptLanguage = document.querySelector("#practice-prompt-language");
const practiceAnswerLanguage = document.querySelector("#practice-answer-language");
const practiceCalibrationLanguage = document.querySelector("#practice-calibration-language");
const practicePromptRenderer = document.querySelector("#practice-prompt-renderer");
const practiceAnswerRenderer = document.querySelector("#practice-answer-renderer");
const practiceCalibrationRenderer = document.querySelector("#practice-calibration-renderer");
const practiceRunStart = document.querySelector("#practice-run-start");
const practiceRunnerHint = document.querySelector("#practice-runner-hint");
const practiceRunOutput = document.querySelector("#practice-run-output");
const practiceResponseText = document.querySelector("#practice-response-text");
const practiceRecordStart = document.querySelector("#practice-record-start");
const practiceRecordStop = document.querySelector("#practice-record-stop");
const practiceAutoComplete = document.querySelector("#practice-auto-complete");
const practiceRecordStatus = document.querySelector("#practice-record-status");
const practiceAssessmentResult = document.querySelector("#practice-assessment-result");
const practiceRunActions = document.querySelector("#practice-run-actions");
const practiceRunAbandon = document.querySelector("#practice-run-abandon");
const corpusSearchInput = document.querySelector("#corpus-search");
const corpusSearchMode = document.querySelector("#corpus-search-mode");
const corpusSearchButton = document.querySelector("#corpus-search-button");
const refreshCorpusButton = document.querySelector("#refresh-corpus");
const promoteCurrentCorpusButton = document.querySelector("#promote-current-corpus");
const corpusStatus = document.querySelector("#corpus-status");
const corpusMediaList = document.querySelector("#corpus-media-list");
const corpusResults = document.querySelector("#corpus-results");
const corpusGraphBuildButton = document.querySelector("#corpus-graph-build");
const corpusGraphStatus = document.querySelector("#corpus-graph-status");
const corpusGraphClusters = document.querySelector("#corpus-graph-clusters");
const corpusPhraseBuildButton = document.querySelector("#corpus-phrase-build");
const corpusPhraseSearchInput = document.querySelector("#corpus-phrase-search");
const corpusPhraseKindSelect = document.querySelector("#corpus-phrase-kind");
const corpusPhraseSearchButton = document.querySelector("#corpus-phrase-search-button");
const corpusPhraseStatus = document.querySelector("#corpus-phrase-status");
const corpusPhraseList = document.querySelector("#corpus-phrase-list");
const corpusPhraseGraphBuildButton = document.querySelector("#corpus-phrase-graph-build");
const corpusPhraseGraphStatus = document.querySelector("#corpus-phrase-graph-status");
const corpusPhraseGraphClusters = document.querySelector("#corpus-phrase-graph-clusters");
const refreshCurrentStatusButton = document.querySelector("#refresh-current-status");
const currentStatusList = document.querySelector("#current-status-list");

let sessionId = null;
let manifestUrl = null;
let localObjectUrl = null;
let currentSourceKind = "none";
let currentSourceLabel = null;
let currentSourceId = null;
let currentSourceMetadata = {};
let operation = 0;

let languageRuntime = null;
let languageSessionId = null;
let languageSessionApiBase = "/api/v1/media";
let languageAudioSocket = null;
let languageEventsSocket = null;
let languageTextIngestUrl = null;
let languageTimelineIngestUrl = null;
let languageAudioSentSamples = 0;
let timelineCalibrationTimer = null;
let lastTimelineCalibrationProbe = null;
let audioContext = null;
let mediaSourceNode = null;
let audioProcessor = null;
let silentGain = null;
let playbackGain = null;
let realtimeSpeechQueue = [];
let realtimeSpeechPlaying = false;
let activeRealtimeSpeechAudio = null;
let interpretationCapabilities = null;
let captionHideTimer = null;
let captionPresentationTimer = null;
let captionSweepTimer = null;
let activeCueId = null;
let latestSourceCueId = null;
let captionSequence = 0;
let lastPresentationWasLate = false;
let peekOriginalUntil = 0;
let peekTranslationUntil = 0;
let peekTimer = null;
const captionState = new Map();
const mediaAssociations = new Map();
const associationByUnit = new Map();
const finalCueOrder = [];
const lateTranslationQueue = [];
let localSubtitleTrack = null;
const activeSubtitleUnitIds = new Set();
const prefetchedSubtitleUnitIds = new Set();
let subtitleSyncGeneration = 0;
let practiceResumeState = null;
let practiceRecipes = [];
let practiceLibraryItems = [];
let activePracticeItem = null;
let activePracticeRun = null;
let activePracticeAssessment = null;
let learnerMicStream = null;
let learnerMicContext = null;
let learnerMicSource = null;
let learnerMicProcessor = null;
let learnerMicSilentGain = null;
let learnerPcmChunks = [];
let learnerRecordedSamples = 0;
let learnerRecordingTimeout = null;
let speechCapabilities = null;
let activePracticeSpeechAudio = null;
let corpusMediaItems = [];
let corpusHighlightTimer = null;

const TRANSLATION_WAIT_MS = 6500;
const PRESENTATION_MIN_MS = 1100;
const PRESENTATION_MAX_MS = 4200;
const CAPTION_BUFFER_MAX = 300;
const CAPTION_BUFFER_WINDOW_MS = 5 * 60 * 1000;

languageEnabled.checked =
  localStorage.getItem("jp-dtt-language-enabled") !== "false";
audioPipelineEnabled.checked =
  localStorage.getItem("jp-dtt-audio-pipeline-enabled") !== "false";
subtitlePipelineEnabled.checked =
  localStorage.getItem("jp-dtt-subtitle-pipeline-enabled") === "true";
sourceLanguageSelect.value =
  localStorage.getItem("jp-dtt-source-language") || "auto";
targetLanguageSelect.value =
  localStorage.getItem("jp-dtt-target-language") || "zh-Hans";
interpretationEnabled.checked =
  localStorage.getItem("jp-dtt-interpretation-enabled") === "true";
interpretationLanguage.value =
  localStorage.getItem("jp-dtt-interpretation-language") || targetLanguageSelect.value || "zh-Hans";
interpretationPolicy.value =
  localStorage.getItem("jp-dtt-interpretation-policy") || "stable_phrase";
interpretationAdvisor.value =
  localStorage.getItem("jp-dtt-interpretation-advisor") || "builtin-heuristic-v1";
interpretationShadowAdvisor.value =
  localStorage.getItem("jp-dtt-interpretation-shadow-advisor") || "builtin-trajectory-v1";
interpretationAudioMode.value =
  localStorage.getItem("jp-dtt-interpretation-audio-mode") || "duck";
if (corpusIndexMode) corpusIndexMode.value = localStorage.getItem("jp-dtt-corpus-index-mode") || "auto";
originalVisibilitySelect.value =
  localStorage.getItem("jp-dtt-original-visibility") || "always";
translationVisibilitySelect.value =
  localStorage.getItem("jp-dtt-translation-visibility") || "peek";
updateSubtitleSourceNote();

function setText(selector, value) {
  const element = document.querySelector(selector);
  if (element) element.textContent = value;
}

function setStatus(value) {
  setText("#status", value);
}

function setLanguageStatus(value) {
  setText("#language-status", value);
}

function setCorpusStatus(value) {
  if (corpusStatus) corpusStatus.textContent = value;
}

function corpusAnchor(record) {
  const locator = record?.media_locator || {};
  const media = locator.media_temporal;
  if (media?.domain === "media" && media.start_ms != null) return media;
  const temporal = locator.temporal;
  if (temporal?.domain === "media" && temporal.start_ms != null) return temporal;
  return null;
}

function corpusSourceMatches(record) {
  const source = record?.media_locator?.source || {};
  if (currentSourceId && source.source_id) return String(source.source_id) === String(currentSourceId);
  if (currentSourceLabel && source.label) return String(source.label) === String(currentSourceLabel);
  return false;
}

function clearCorpusHighlight() {
  clearTimeout(corpusHighlightTimer);
  document.querySelector(".corpus-highlight")?.remove();
}

function showCorpusSpatialHighlight(record) {
  clearCorpusHighlight();
  const spatial = record?.media_locator?.spatial;
  if (!spatial || !["normalized", "viewport_normalized"].includes(spatial.coordinate_space)) return;
  const wrap = video.closest(".video-wrap");
  if (!wrap) return;
  const box = document.createElement("div");
  box.className = "corpus-highlight";
  box.style.left = `${Math.max(0, Number(spatial.x || 0)) * 100}%`;
  box.style.top = `${Math.max(0, Number(spatial.y || 0)) * 100}%`;
  box.style.width = `${Math.max(0.01, Number(spatial.width || 0)) * 100}%`;
  box.style.height = `${Math.max(0.01, Number(spatial.height || 0)) * 100}%`;
  wrap.append(box);
  corpusHighlightTimer = setTimeout(clearCorpusHighlight, 6000);
}

function jumpToCorpusContext(record) {
  const anchor = corpusAnchor(record);
  if (!anchor) {
    setCorpusStatus("这条语料没有可回跳的 media time；仍可从语料文本进入练习。");
    return;
  }
  if (!corpusSourceMatches(record)) {
    const source = record?.media_locator?.source || {};
    setCorpusStatus(`请先打开对应媒体：${source.label || source.source_id || record.media_id}；打开后可直接跳转到现场。`);
    return;
  }
  if (hasActiveMedia() && !practiceResumeState) {
    practiceResumeState = { time: Number(video.currentTime || 0), wasPlaying: !video.paused };
    resumeFromPracticeButton.disabled = false;
  }
  video.pause();
  video.currentTime = Math.max(0, Number(anchor.start_ms) / 1000 - 2.0);
  showCorpusSpatialHighlight(record);
  setCorpusStatus(`已跳到现场 ${Math.max(0, Number(anchor.start_ms) / 1000).toFixed(2)}s；可现场播放、对照或加入练习。`);
}

async function saveCorpusRecordAsPractice(record, startPractice = false) {
  const response = await fetch(`/api/v1/corpus/records/${encodeURIComponent(record.record_id)}/practice`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tags: ["from-corpus", record.media_id] }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  await loadPracticeLibrary();
  setCorpusStatus("已从媒体语料创建 PracticeItem。媒体事实仍留在 Corpus，学习进度独立记录。");
  if (startPractice && body.item) openPracticeRunner(body.item);
  return body.item;
}

function corpusRecordTitle(record) {
  const matched = record.matched_views || [];
  const preferred = matched[0] || (record.language_views || [])[0];
  return preferred?.text || record.record_id;
}

function renderCorpusRecords(records, mediaTitleById = new Map()) {
  if (!corpusResults) return;
  corpusResults.replaceChildren();
  if (!records?.length) {
    corpusResults.textContent = "没有匹配语料。";
    return;
  }
  for (const record of records) {
    const card = document.createElement("article");
    card.className = "corpus-record-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = corpusRecordTitle(record);
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = mediaTitleById.get(record.media_id) || record.media_id;
    header.append(title, badge);
    const meta = document.createElement("div");
    meta.className = "corpus-record-meta";
    const anchor = corpusAnchor(record);
    const origins = record.metadata?.evidence_origins || [];
    const bestMatch = (record.matched_views || [])[0];
    const semanticScore = Number(bestMatch?.semantic_score);
    const matchInfo = Number.isFinite(semanticScore)
      ? ` · semantic: ${semanticScore.toFixed(3)}`
      : (bestMatch?.matched_term ? ` · ${bestMatch.match_kind || "literal"}: ${bestMatch.matched_term}` : "");
    meta.textContent = `${anchor?.start_ms != null ? `${(Number(anchor.start_ms) / 1000).toFixed(2)}s · ` : ""}${origins.join(" + ") || "media text"}${matchInfo}`;
    const text = document.createElement("div");
    text.className = "corpus-record-text";
    text.textContent = (record.matched_views || record.language_views || []).map((view) => `[${view.language}] ${view.text}`).join("\n");
    const actions = document.createElement("div");
    actions.className = "corpus-actions";
    const context = document.createElement("button");
    context.type = "button";
    context.textContent = "进入现场";
    context.addEventListener("click", () => jumpToCorpusContext(record));
    const save = document.createElement("button");
    save.type = "button";
    save.textContent = "加入练习";
    save.addEventListener("click", () => saveCorpusRecordAsPractice(record, false).catch((error) => setCorpusStatus(`保存失败：${error.message}`)));
    const practice = document.createElement("button");
    practice.type = "button";
    practice.textContent = "立即练习";
    practice.addEventListener("click", () => saveCorpusRecordAsPractice(record, true).catch((error) => setCorpusStatus(`进入练习失败：${error.message}`)));
    actions.append(context, save, practice);
    card.append(header, meta, text, actions);
    corpusResults.append(card);
  }
}

async function loadCorpusMedia() {
  if (!corpusMediaList) return;
  const response = await fetch("/api/v1/corpus/media");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  corpusMediaItems = body.media || [];
  corpusMediaList.replaceChildren();
  if (!corpusMediaItems.length) {
    corpusMediaList.textContent = "媒体语料库还是空的；播放启用了 Corpus 索引的媒体后会自动生成。";
    return;
  }
  for (const media of corpusMediaItems) {
    const card = document.createElement("article");
    card.className = "corpus-media-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = media.title || media.media_id;
    const count = document.createElement("span");
    count.className = "badge";
    count.textContent = `${media.record_count || 0} 条`;
    header.append(title, count);
    const meta = document.createElement("div");
    meta.className = "corpus-record-meta";
    meta.textContent = `${media.source?.kind || "media"} · ${(media.collections || []).join(" / ") || "未分类"} · ${media.index_mode}`;
    const actions = document.createElement("div");
    actions.className = "corpus-actions";
    const browse = document.createElement("button");
    browse.type = "button";
    browse.textContent = "浏览本视频语料";
    browse.addEventListener("click", async () => {
      const response = await fetch(`/api/v1/corpus/media/${encodeURIComponent(media.media_id)}`);
      const detail = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(detail.detail || `HTTP ${response.status}`);
      renderCorpusRecords(detail.records || [], new Map([[media.media_id, media.title || media.media_id]]));
      setCorpusStatus(`${media.title || media.media_id} · ${(detail.records || []).length} 条自然语料`);
    });
    actions.append(browse);
    card.append(header, meta, actions);
    corpusMediaList.append(card);
  }
}

async function searchCorpus() {
  const query = String(corpusSearchInput?.value || "").trim();
  if (!query) {
    setCorpusStatus("输入词汇、表达或任意语言译文后搜索。 ");
    return;
  }
  const mode = String(corpusSearchMode?.value || "auto");
  const response = await fetch(`/api/v1/corpus/search?q=${encodeURIComponent(query)}&mode=${encodeURIComponent(mode)}&limit=200`);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  const mediaMap = new Map((body.media || []).map((item) => [item.media_id, item.title || item.media_id]));
  renderCorpusRecords(body.records || [], mediaMap);
  const variants = (body.variants || []).slice(0, 8).map((item) => `${item.surface}×${item.count}`).join("、");
  const expressions = (body.expressions || []).slice(0, 6).map((item) => `[${item.language}] ${item.text}×${item.count}`).join("、");
  const plan = body.search_plan || {};
  const analyzer = plan.analyzer || plan.provider || plan.mode || "literal";
  const degraded = body.semantic_degraded ? " · 语义 Provider 未配置，已退化为精确检索" : "";
  setCorpusStatus(`“${query}”找到 ${body.total_records || 0} 个现场，分布在 ${body.total_media || 0} 个视频/媒体中。${variants ? ` 命中表面形：${variants}。` : ""}${expressions ? ` 相关原表达：${expressions}。` : ""} [${analyzer}]${degraded}`);
}

async function loadCorpusSearchCapabilities() {
  if (!corpusSearchMode) return;
  try {
    const response = await fetch("/api/v1/corpus/search/capabilities");
    const body = await response.json().catch(() => ({}));
    if (!response.ok) return;
    const semanticOption = corpusSearchMode.querySelector('option[value="semantic"]');
    if (semanticOption) {
      const available = Boolean(body.semantic_search);
      semanticOption.disabled = !available;
      semanticOption.textContent = available
        ? "语义概念"
        : "语义概念（未配置 Embedding）";
      semanticOption.title = body.semantic?.reason || body.semantic?.model || "";
    }
  } catch (_) {
    // Exact corpus search remains usable even if capability discovery fails.
  }
}

function setCorpusGraphStatus(value) {
  if (corpusGraphStatus) corpusGraphStatus.textContent = value;
}

async function showGraphExpression(expression, scopeId) {
  const response = await fetch(`/api/v1/corpus/graph/expressions/${encodeURIComponent(expression.expression_id)}?scope_id=${encodeURIComponent(scopeId)}`);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  const mediaMap = new Map(corpusMediaItems.map((item) => [item.media_id, item.title || item.media_id]));
  renderCorpusRecords(body.records || [], mediaMap);
  setCorpusStatus(`[${body.language}] ${body.text} · ${body.records?.length || 0} 个真实现场；可逐条回到原媒体、加入练习或立即训练。`);
  document.querySelector("#corpus-workspace")?.setAttribute("open", "");
}

function renderGraphClusterDetail(container, detail) {
  container.replaceChildren();
  const summary = document.createElement("div");
  summary.className = "corpus-record-meta";
  summary.textContent = `${detail.member_count || 0} 个表达 · ${detail.evidence_count || 0} 个证据现场 · ${detail.media_count || 0} 个媒体 · min=${Number(detail.min_pair_score || 0).toFixed(3)} · avg=${Number(detail.avg_pair_score || 0).toFixed(3)}`;
  container.append(summary);
  for (const expression of detail.expressions || []) {
    const row = document.createElement("div");
    row.className = "concept-expression-row";
    const text = document.createElement("span");
    text.textContent = `[${expression.language}] ${expression.text} · ${expression.evidence_count} 次 / ${expression.media_count} 媒体`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "查看现场";
    button.addEventListener("click", () => showGraphExpression(expression, detail.scope_id).catch((error) => setCorpusGraphStatus(`加载表达现场失败：${error.message}`)));
    row.append(text, button);
    container.append(row);
  }
}

function renderGraphClusters(body) {
  if (!corpusGraphClusters) return;
  corpusGraphClusters.replaceChildren();
  const clusters = body.clusters || [];
  if (!clusters.length) {
    corpusGraphClusters.textContent = body.built ? "当前阈值下没有形成多成员概念簇。" : "图谱尚未构建。";
    return;
  }
  for (const cluster of clusters) {
    const card = document.createElement("article");
    card.className = "concept-cluster-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = `[${cluster.representative_language || "und"}] ${cluster.representative_text || cluster.cluster_id}`;
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = `${cluster.member_count || 0} 表达 · ${cluster.media_count || 0} 媒体`;
    header.append(title, badge);
    const meta = document.createElement("div");
    meta.className = "corpus-record-meta";
    meta.textContent = `${(cluster.languages || []).join(" / ")} · evidence=${cluster.evidence_count || 0} · min=${Number(cluster.min_pair_score || 0).toFixed(3)}`;
    const actions = document.createElement("div");
    actions.className = "corpus-actions";
    const expand = document.createElement("button");
    expand.type = "button";
    expand.textContent = "展开表达 / 现场";
    const detail = document.createElement("div");
    detail.className = "concept-cluster-detail";
    detail.hidden = true;
    expand.addEventListener("click", async () => {
      if (!detail.hidden) {
        detail.hidden = true;
        return;
      }
      const response = await fetch(`/api/v1/corpus/graph/clusters/${encodeURIComponent(cluster.cluster_id)}`);
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
      renderGraphClusterDetail(detail, payload);
      detail.hidden = false;
    });
    actions.append(expand);
    card.append(header, meta, actions, detail);
    corpusGraphClusters.append(card);
  }
}

async function loadConceptGraph({ rebuild = false } = {}) {
  if (!corpusGraphClusters) return;
  if (rebuild) {
    setCorpusGraphStatus("正在用当前 Semantic Provider 构建表达图谱……");
    const response = await fetch("/api/v1/corpus/graph/rebuild", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
    setCorpusGraphStatus(`图谱已构建：${body.expression_count || 0} 个表达，${body.edge_count || 0} 条语义邻边，${body.cluster_count || 0} 个保守概念簇${body.truncated ? "；达到表达上限，当前为有界图谱" : ""}。`);
  }
  const response = await fetch("/api/v1/corpus/graph/clusters?limit=100");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  renderGraphClusters(body);
  if (!rebuild) {
    setCorpusGraphStatus(body.built
      ? `当前图谱：${body.total || 0} 个概念簇${body.stale ? "；Corpus 已有更新，建议刷新图谱" : ""}。图谱只用于浏览/学习，不改变原始证据。`
      : "图谱尚未构建；需要先配置 Semantic Embedding Provider，再点击“构建/刷新表达图谱”。");
  }
}

function setCorpusPhraseStatus(value) {
  if (corpusPhraseStatus) corpusPhraseStatus.textContent = value;
}

async function showPhraseEvidence(phrase, scopeId) {
  const response = await fetch(`/api/v1/corpus/phrases/${encodeURIComponent(phrase.phrase_id)}?scope_id=${encodeURIComponent(scopeId)}`);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  const mediaMap = new Map(corpusMediaItems.map((item) => [item.media_id, item.title || item.media_id]));
  renderCorpusRecords(body.records || [], mediaMap);
  const labels = body.metadata?.construction_labels || [];
  setCorpusStatus(`${labels[0] || body.text} · ${body.occurrence_count || 0} 次出现 / ${body.media_count || 0} 个媒体。已展开对应真实语料现场，可进入原视频、加入练习或立即训练。`);
  document.querySelector("#corpus-workspace")?.setAttribute("open", "");
}

function renderPhraseNodes(body) {
  if (!corpusPhraseList) return;
  corpusPhraseList.replaceChildren();
  const phrases = body.phrases || [];
  if (!phrases.length) {
    corpusPhraseList.textContent = body.built ? "当前筛选条件下没有短语/构式候选。" : "短语库尚未构建。";
    return;
  }
  for (const phrase of phrases) {
    const card = document.createElement("article");
    card.className = "phrase-node-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    const label = phrase.metadata?.construction_labels?.[0] || phrase.text;
    title.textContent = `[${phrase.language || "und"}] ${label}`;
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = `${phrase.occurrence_count || 0} 次 · ${phrase.media_count || 0} 媒体`;
    header.append(title, badge);
    const meta = document.createElement("div");
    meta.className = "corpus-record-meta";
    meta.textContent = `${(phrase.kinds || []).join(" / ")} · ${(phrase.extractor_ids || []).join(" + ")} · evidence=${phrase.evidence_count || 0} · score=${Number(phrase.score || 0).toFixed(2)}`;
    const surface = document.createElement("div");
    surface.className = "phrase-surface";
    surface.textContent = phrase.text;
    const actions = document.createElement("div");
    actions.className = "corpus-actions";
    const show = document.createElement("button");
    show.type = "button";
    show.textContent = "查看真实用例 / 现场";
    show.addEventListener("click", () => showPhraseEvidence(phrase, body.scope_id).catch((error) => setCorpusPhraseStatus(`加载短语现场失败：${error.message}`)));
    actions.append(show);
    card.append(header, meta, surface, actions);
    corpusPhraseList.append(card);
  }
}

async function loadPhraseMining({ rebuild = false } = {}) {
  if (!corpusPhraseList) return;
  if (rebuild) {
    setCorpusPhraseStatus("正在从当前 Corpus 挖掘重复片段与构式候选……");
    const response = await fetch("/api/v1/corpus/phrases/rebuild", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
    const p = body.parameters || {};
    setCorpusPhraseStatus(`短语挖掘完成：${body.phrase_count || 0} 个候选${p.source_views_truncated ? `；仅处理前 ${p.max_source_views} 个 source LanguageView（当前为有界挖掘）` : ""}。`);
  }
  const query = String(corpusPhraseSearchInput?.value || "").trim();
  const kind = String(corpusPhraseKindSelect?.value || "").trim();
  const params = new URLSearchParams({ limit: "200" });
  if (query) params.set("q", query);
  if (kind) params.set("kind", kind);
  const response = await fetch(`/api/v1/corpus/phrases?${params.toString()}`);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  renderPhraseNodes(body);
  if (!rebuild) {
    setCorpusPhraseStatus(body.built
      ? `当前短语库：共 ${body.total || 0} 个节点${body.stale ? "；Corpus 已更新，建议重新挖掘" : ""}。短语节点只用于检索/学习，不改变原始语料。`
      : "短语库尚未构建；点击“挖掘/刷新短语构式”。");
  }
}

function setCorpusPhraseGraphStatus(value) {
  if (corpusPhraseGraphStatus) corpusPhraseGraphStatus.textContent = value;
}

function renderPhraseGraphClusterDetail(container, body) {
  container.replaceChildren();
  for (const phrase of body.phrases || []) {
    const row = document.createElement("div");
    row.className = "graph-expression-row";
    const label = phrase.metadata?.construction_labels?.[0] || phrase.text;
    const text = document.createElement("span");
    text.textContent = `[${phrase.language || "und"}] ${label} · ${phrase.occurrence_count || 0}次 / ${phrase.media_count || 0}媒体`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "查看真实用例";
    button.addEventListener("click", () => showPhraseEvidence(phrase, body.scope_id).catch((error) => setCorpusPhraseGraphStatus(`加载短语现场失败：${error.message}`)));
    row.append(text, button);
    container.append(row);
  }
}

function renderPhraseGraphClusters(body) {
  if (!corpusPhraseGraphClusters) return;
  corpusPhraseGraphClusters.replaceChildren();
  const clusters = body.clusters || [];
  if (!clusters.length) {
    corpusPhraseGraphClusters.textContent = body.built ? "当前阈值下没有形成多成员短语概念簇。" : "短语语义图尚未构建。";
    return;
  }
  for (const cluster of clusters) {
    const card = document.createElement("article");
    card.className = "graph-cluster-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = `[${cluster.representative_language || "und"}] ${cluster.representative_text || "Phrase Cluster"}`;
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = `${cluster.member_count || 0} 构式 · ${cluster.evidence_count || 0} 证据`;
    header.append(title, badge);
    const meta = document.createElement("div");
    meta.className = "corpus-record-meta";
    meta.textContent = `${(cluster.languages || []).join(" / ")} · min=${Number(cluster.min_pair_score || 0).toFixed(3)} · avg=${Number(cluster.avg_pair_score || 0).toFixed(3)} · ${(cluster.kinds || []).join(" / ")}`;
    const actions = document.createElement("div");
    actions.className = "corpus-actions";
    const expand = document.createElement("button");
    expand.type = "button";
    expand.textContent = "展开构式 / 现场";
    const detail = document.createElement("div");
    detail.className = "graph-cluster-detail";
    detail.hidden = true;
    expand.addEventListener("click", async () => {
      if (!detail.hidden) { detail.hidden = true; return; }
      const response = await fetch(`/api/v1/corpus/phrases/graph/clusters/${encodeURIComponent(cluster.cluster_id)}`);
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
      renderPhraseGraphClusterDetail(detail, payload);
      detail.hidden = false;
    });
    actions.append(expand);
    card.append(header, meta, actions, detail);
    corpusPhraseGraphClusters.append(card);
  }
}

async function loadPhraseSemanticGraph({ rebuild = false } = {}) {
  if (!corpusPhraseGraphClusters) return;
  if (rebuild) {
    // Keep the dependency explicit: graph nodes come from the current Phrase Index.
    await loadPhraseMining({ rebuild: true });
    setCorpusPhraseGraphStatus("正在为 PhraseNode 建立语义向量、邻边与保守 Cluster……");
    const response = await fetch("/api/v1/corpus/phrases/graph/rebuild", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
    setCorpusPhraseGraphStatus(`短语语义图已构建：${body.node_count || 0} 个 PhraseNode，${body.edge_count || 0} 条语义邻边，${body.cluster_count || 0} 个保守概念簇${body.truncated ? "；达到 PhraseNode 上限，当前为有界图谱" : ""}。`);
  }
  const response = await fetch("/api/v1/corpus/phrases/graph/clusters?limit=100");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  renderPhraseGraphClusters(body);
  if (!rebuild) {
    setCorpusPhraseGraphStatus(body.built
      ? `当前短语语义图：${body.total || 0} 个概念簇${body.stale ? "；Phrase/Corpus 已更新，建议刷新" : ""}。Cluster 只用于浏览/学习，不把不同构式合并为同一事实。`
      : "短语语义图尚未构建；需要先挖掘 PhraseNode 并配置 Semantic Embedding Provider。");
  }
}

function setPracticeStatus(value) {
  if (practiceStatus) practiceStatus.textContent = value;
}

function currentPracticeCandidate() {
  const unitId = latestSourceCueId || activeCueId;
  if (!unitId || !captionState.has(unitId)) return null;
  const group = associationForUnit(unitId);
  if (group?.association_id) {
    return { unitId, associationId: group.association_id };
  }
  return { unitId, associationId: null };
}

async function promoteCurrentCorpusSelection() {
  if (!languageSessionId) throw new Error("当前没有 MediaSession");
  const candidate = currentPracticeCandidate();
  if (!candidate) throw new Error("当前还没有 final 语言内容可以永久保存");
  const payload = { session_id: languageSessionId };
  if (candidate.associationId) payload.association_id = candidate.associationId;
  else payload.unit_id = candidate.unitId;
  const response = await fetch("/api/v1/corpus/promote", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  setCorpusStatus(`已永久保存当前语料：${corpusRecordTitle(body.record || {})}。Session 仍保持 ${body.session_index_mode || "当前"} 索引策略。`);
  await loadCorpusMedia();
  return body.record;
}

async function saveCurrentPractice() {
  if (!languageSessionId) throw new Error("当前没有 MediaSession");
  const candidate = currentPracticeCandidate();
  if (!candidate) throw new Error("当前还没有可保存的语言内容");
  const payload = {
    session_id: languageSessionId,
    context_before: 1,
    context_after: 1,
    tags: [currentSourceKind === "local" ? "local-media" : "media"],
  };
  if (candidate.associationId) payload.association_id = candidate.associationId;
  else payload.unit_id = candidate.unitId;
  const response = await fetch("/api/v1/practice/items", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  setPracticeStatus(`已保存：${body.item?.title || body.item?.practice_id || "当前练习"}`);
  await loadPracticeLibrary();
  return body.item;
}

function practiceAnchor(item) {
  const locator = item?.media_locator || {};
  if (locator.media_temporal?.domain === "media") return locator.media_temporal;
  if (locator.temporal?.domain === "media") return locator.temporal;
  return null;
}

function canJumpToPracticeSource(item) {
  if (!hasActiveMedia()) return false;
  const label = item?.source?.label || null;
  if (!label || !currentSourceLabel) return true;
  return label === currentSourceLabel;
}

function jumpToPracticeContext(item) {
  const anchor = practiceAnchor(item);
  if (!anchor || anchor.start_ms == null) {
    setPracticeStatus("该练习暂时没有可回跳的 media 时间锚点");
    return;
  }
  if (!canJumpToPracticeSource(item)) {
    setPracticeStatus(`请先重新打开来源媒体：${item?.source?.label || "未知来源"}`);
    return;
  }
  if (!practiceResumeState) {
    practiceResumeState = { time: Number(video.currentTime || 0), wasPlaying: !video.paused };
  }
  video.pause();
  video.currentTime = Math.max(0, Number(anchor.start_ms) / 1000 - 0.8);
  resumeFromPracticeButton.disabled = false;
  setPracticeStatus("已暂停并回到该练习的原始语境；可手动播放/循环，完成后点“继续原视频”。");
}

function resumeFromPractice() {
  if (!practiceResumeState) return;
  const state = practiceResumeState;
  practiceResumeState = null;
  video.currentTime = Math.max(0, Number(state.time || 0));
  if (state.wasPlaying) video.play().catch(() => {});
  resumeFromPracticeButton.disabled = true;
  setPracticeStatus("已返回进入练习前的播放位置");
}

function playPracticeAudio(item) {
  const asset = (item?.assets || []).find((entry) => entry.kind === "audio_clip");
  if (!asset) {
    setPracticeStatus("这个练习没有独立保存的原始音频；可尝试回到原媒体语境。");
    return;
  }
  const url = `/api/v1/practice/items/${encodeURIComponent(item.practice_id)}/assets/${encodeURIComponent(asset.asset_id)}`;
  new Audio(url).play().catch((error) => setPracticeStatus(`音频播放失败：${error.message}`));
}

function renderPracticeLibrary(items) {
  if (!practiceList) return;
  practiceList.replaceChildren();
  if (!items.length) {
    practiceList.textContent = "练习库还是空的。播放媒体后，在想回看的句子/字幕/画面文字上点击“保存当前练习”。";
    return;
  }
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "practice-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = item.title || item.practice_id;
    header.append(title);
    const meta = document.createElement("div");
    meta.className = "practice-meta";
    const modalities = item.metadata?.evidence_modalities || [];
    const origins = item.metadata?.evidence_origins || [];
    const schedule = item.progress?.schedule || {};
    const dueLabel = schedule.due_at ? ` · 下次 ${new Date(schedule.due_at).toLocaleString()}` : " · 新条目/待安排";
    meta.textContent = `${item.source?.label || item.source?.kind || "media"} · ${modalities.join("+") || "text"} · ${origins.join("+") || "unknown"} · 练习 ${item.progress?.attempts || 0} 次${dueLabel}`;
    const actions = document.createElement("div");
    actions.className = "practice-actions";

    if ((item.assets || []).some((entry) => entry.kind === "audio_clip")) {
      const play = document.createElement("button");
      play.textContent = "播放原句音频";
      play.addEventListener("click", () => playPracticeAudio(item));
      actions.append(play);
    }
    if (practiceAnchor(item)) {
      const context = document.createElement("button");
      context.textContent = "回到原始语境";
      context.addEventListener("click", () => jumpToPracticeContext(item));
      actions.append(context);
    }
    const start = document.createElement("button");
    start.className = "start-practice";
    start.textContent = "开始练习";
    start.addEventListener("click", () => openPracticeRunner(item));
    actions.append(start);

    const enrich = document.createElement("button");
    enrich.textContent = "补译语言";
    enrich.addEventListener("click", async () => {
      const language = window.prompt("输入要补充的语言代码，例如 ja / zh-Hans / en");
      if (!language?.trim()) return;
      const response = await fetch(`/api/v1/practice/items/${encodeURIComponent(item.practice_id)}/language-views`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language: language.trim() }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      setPracticeStatus(`已补充 ${language.trim()} LanguageView`);
      await loadPracticeLibrary();
    });
    actions.append(enrich);

    const remove = document.createElement("button");
    remove.textContent = "删除";
    remove.addEventListener("click", async () => {
      const response = await fetch(`/api/v1/practice/items/${encodeURIComponent(item.practice_id)}`, { method: "DELETE" });
      if (response.ok) {
        setPracticeStatus("练习已删除");
        await loadPracticeLibrary();
      }
    });
    actions.append(remove);

    const views = document.createElement("div");
    views.className = "practice-views";
    for (const view of item.language_views || []) {
      const details = document.createElement("details");
      details.className = "practice-view";
      const summary = document.createElement("summary");
      summary.textContent = `${view.language} · ${view.provenance === "source" ? "原始表达" : "译文"}${view.backend ? ` · ${view.backend}` : ""}`;
      const text = document.createElement("p");
      text.textContent = view.text;
      details.append(summary, text);
      views.append(details);
    }
    card.append(header, meta, actions, views);
    practiceList.append(card);
  }
}

async function loadPracticeLibrary() {
  if (!practiceList) return;
  const response = await fetch("/api/v1/practice/items");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  practiceLibraryItems = body.items || [];
  renderPracticeLibrary(practiceLibraryItems);
}


async function loadPracticeReviewQueue() {
  const response = await fetch("/api/v1/practice/review/queue?limit=20");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  const byId = new Map(practiceLibraryItems.map((item) => [item.practice_id, item]));
  const ordered = (body.items || []).map((entry) => byId.get(entry.practice_id)).filter(Boolean);
  renderPracticeLibrary(ordered);
  const dueCount = (body.items || []).filter((entry) => entry.due).length;
  setPracticeStatus(`今日复习队列：${ordered.length} 条 · 到期/新条目 ${dueCount} 条；每条会自动推荐较弱的练习配方。`);
}


async function saveAndPracticeCurrent() {
  const item = await saveCurrentPractice();
  if (!item) throw new Error("保存练习失败");
  if (hasActiveMedia() && !practiceResumeState) {
    practiceResumeState = { time: Number(video.currentTime || 0), wasPlaying: !video.paused };
    video.pause();
    resumeFromPracticeButton.disabled = false;
  }
  const anchor = practiceAnchor(item);
  if (anchor?.start_ms != null && canJumpToPracticeSource(item)) {
    video.currentTime = Math.max(0, Number(anchor.start_ms) / 1000 - 0.35);
  }
  openPracticeRunner(item);
  setPracticeStatus("已冻结当前语境并进入 Practice Runner；完成后可继续原视频。");
}

function practiceSourceLanguage(item) {
  const preferred = (item?.evidence_units || []).find((unit) => unit.unit_id === item?.preferred_unit_id);
  if (preferred?.source_language) return preferred.source_language;
  const sourceView = (item?.language_views || []).find((view) => view.provenance === "source");
  return sourceView?.language || "und";
}

function practiceLanguages(item) {
  const languages = [];
  for (const view of item?.language_views || []) {
    const language = String(view.language || "").trim();
    if (language && !languages.includes(language)) languages.push(language);
  }
  return languages;
}

function fillPracticeLanguageSelect(select, item, preferred = null) {
  if (!select) return;
  const source = practiceSourceLanguage(item);
  const languages = practiceLanguages(item);
  select.replaceChildren();
  if (!languages.length) languages.push(source);
  for (const language of languages) {
    const option = document.createElement("option");
    option.value = language;
    option.textContent = language === source ? `${language} · source` : language;
    select.append(option);
  }
  if (preferred && languages.includes(preferred)) select.value = preferred;
}

async function loadPracticeRecipes() {
  const response = await fetch("/api/v1/practice/recipes");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  practiceRecipes = body.recipes || [];
  if (practiceRecipeSelect) {
    practiceRecipeSelect.replaceChildren();
    for (const recipe of practiceRecipes) {
      const option = document.createElement("option");
      option.value = recipe.recipe_id;
      option.textContent = recipe.name || recipe.recipe_id;
      option.title = recipe.description || "";
      practiceRecipeSelect.append(option);
    }
  }
}

function defaultPracticeSlotLanguages(item) {
  const source = practiceSourceLanguage(item);
  const translations = (item?.language_views || [])
    .filter((view) => view.provenance === "translation")
    .map((view) => view.language)
    .filter((value, index, array) => value && array.indexOf(value) === index);
  return {
    prompt: translations[0] || source,
    answer: translations[0] || source,
    calibration: translations[1] || translations[0] || source,
  };
}

function openPracticeRunner(item) {
  activePracticeItem = item;
  activePracticeRun = null;
  activePracticeAssessment = null;
  cleanupLearnerRecorder().catch(() => {});
  if (practiceAutoComplete) practiceAutoComplete.disabled = true;
  if (practiceAssessmentResult) practiceAssessmentResult.replaceChildren();
  if (practiceRecordStart) practiceRecordStart.disabled = true;
  if (practiceRunner) practiceRunner.hidden = false;
  if (practiceRunnerTitle) practiceRunnerTitle.textContent = `Practice Runner · ${item.title || item.practice_id}`;
  const defaults = defaultPracticeSlotLanguages(item);
  fillPracticeLanguageSelect(practicePromptLanguage, item, defaults.prompt);
  fillPracticeLanguageSelect(practiceAnswerLanguage, item, defaults.answer);
  fillPracticeLanguageSelect(practiceCalibrationLanguage, item, defaults.calibration);
  if (practiceRecipeSelect && practiceRecipes.some((recipe) => recipe.recipe_id === "reverse_reconstruction")) {
    practiceRecipeSelect.value = "reverse_reconstruction";
  }
  fetch(`/api/v1/practice/items/${encodeURIComponent(item.practice_id)}/recommendation`)
    .then((response) => response.ok ? response.json() : null)
    .then((body) => {
      const recipeId = body?.recommended?.recipe_id;
      if (recipeId && practiceRecipeSelect && practiceRecipes.some((recipe) => recipe.recipe_id === recipeId)) {
        practiceRecipeSelect.value = recipeId;
        if (practiceRunnerHint) practiceRunnerHint.textContent = `自适应建议：${recipeId} · ${body.recommended.reason || "weakness"}`;
      }
    }).catch(() => {});
  if (practiceRunOutput) practiceRunOutput.replaceChildren();
  if (practiceResponseText) practiceResponseText.value = "";
  if (practiceRunActions) practiceRunActions.hidden = true;
  if (practiceRunnerHint) practiceRunnerHint.textContent = "选择配方与语言槽；同一真实语料无需复制就能切换练法。";
  practiceRunner?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function closePracticeRunner() {
  cleanupLearnerRecorder().catch(() => {});
  activePracticeSpeechAudio?.pause?.();
  activePracticeSpeechAudio = null;
  window.speechSynthesis?.cancel?.();
  practiceRunner?.setAttribute("hidden", "");
  activePracticeItem = null;
  activePracticeRun = null;
  activePracticeAssessment = null;
  if (practiceRecordStart) practiceRecordStart.disabled = true;
  if (practiceRecordStop) practiceRecordStop.disabled = true;
  if (practiceAutoComplete) practiceAutoComplete.disabled = true;
  if (practiceRunOutput) practiceRunOutput.replaceChildren();
  if (practiceRunActions) practiceRunActions.hidden = true;
}

function practiceBindingRevealed(run, binding) {
  return binding.visibility === "always" || (run.revealed_channels || []).includes(binding.channel);
}

function practiceAudioUrl(item, asset) {
  return `/api/v1/practice/items/${encodeURIComponent(item.practice_id)}/assets/${encodeURIComponent(asset.asset_id)}`;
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

async function loadSpeechCapabilities() {
  const response = await fetch("/api/v1/speech/capabilities");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  speechCapabilities = body;
  return body;
}

function speakWithBrowser(text, language) {
  if (!("speechSynthesis" in window) || typeof SpeechSynthesisUtterance === "undefined") {
    throw new Error("当前浏览器不支持 speechSynthesis，且未配置服务端 TTS");
  }
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(String(text || ""));
  utterance.lang = browserSpeechLanguage(language);
  utterance.rate = 1.0;
  const voices = window.speechSynthesis.getVoices?.() || [];
  const exact = voices.find((voice) => String(voice.lang || "").toLowerCase() === utterance.lang.toLowerCase());
  const base = utterance.lang.split("-")[0].toLowerCase();
  utterance.voice = exact || voices.find((voice) => String(voice.lang || "").toLowerCase().startsWith(base)) || null;
  window.speechSynthesis.speak(utterance);
}

async function speakPracticeBinding(binding) {
  const text = String(binding?.view?.text || "").trim();
  if (!text) throw new Error("这个 LanguageView 没有可朗读文字");
  if (!speechCapabilities) {
    await loadSpeechCapabilities().catch(() => null);
  }
  if (speechCapabilities?.server_speech_available) {
    try {
      const response = await fetch("/api/v1/speech/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language: binding.language, response_format: "mp3" }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      activePracticeSpeechAudio?.pause?.();
      if (activePracticeSpeechAudio?._objectUrl) URL.revokeObjectURL(activePracticeSpeechAudio._objectUrl);
      const audio = new Audio(url);
      audio._objectUrl = url;
      activePracticeSpeechAudio = audio;
      audio.addEventListener("ended", () => {
        if (audio._objectUrl) URL.revokeObjectURL(audio._objectUrl);
        if (activePracticeSpeechAudio === audio) activePracticeSpeechAudio = null;
      }, { once: true });
      await audio.play();
      return;
    } catch (error) {
      setPracticeStatus(`服务端 TTS 不可用，改用浏览器语音：${error.message}`);
    }
  }
  speakWithBrowser(text, binding.language);
}

function setLearnerRecordStatus(message) {
  if (practiceRecordStatus) practiceRecordStatus.textContent = message;
}

function combineLearnerPcmChunks() {
  const output = new Int16Array(learnerRecordedSamples);
  let offset = 0;
  for (const chunk of learnerPcmChunks) {
    output.set(chunk, offset);
    offset += chunk.length;
  }
  return output;
}

async function cleanupLearnerRecorder() {
  if (learnerRecordingTimeout) {
    clearTimeout(learnerRecordingTimeout);
    learnerRecordingTimeout = null;
  }
  try { learnerMicProcessor?.disconnect(); } catch (_) {}
  try { learnerMicSource?.disconnect(); } catch (_) {}
  try { learnerMicSilentGain?.disconnect(); } catch (_) {}
  for (const track of learnerMicStream?.getTracks?.() || []) track.stop();
  if (learnerMicContext && learnerMicContext.state !== "closed") {
    await learnerMicContext.close().catch(() => {});
  }
  learnerMicStream = null;
  learnerMicContext = null;
  learnerMicSource = null;
  learnerMicProcessor = null;
  learnerMicSilentGain = null;
  if (practiceRecordStart) practiceRecordStart.disabled = !activePracticeRun;
  if (practiceRecordStop) practiceRecordStop.disabled = true;
}

async function startLearnerRecording() {
  if (!activePracticeRun) throw new Error("请先开始这一轮练习");
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("当前浏览器不支持麦克风 getUserMedia");
  await cleanupLearnerRecorder();
  learnerPcmChunks = [];
  learnerRecordedSamples = 0;
  activePracticeAssessment = null;
  if (practiceAutoComplete) practiceAutoComplete.disabled = true;
  if (practiceAssessmentResult) practiceAssessmentResult.replaceChildren();

  learnerMicStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) throw new Error("当前浏览器不支持 Web Audio API");
  learnerMicContext = new AudioContextClass();
  learnerMicSource = learnerMicContext.createMediaStreamSource(learnerMicStream);
  learnerMicProcessor = learnerMicContext.createScriptProcessor(4096, 1, 1);
  learnerMicSilentGain = learnerMicContext.createGain();
  learnerMicSilentGain.gain.value = 0;
  learnerMicSource.connect(learnerMicProcessor);
  learnerMicProcessor.connect(learnerMicSilentGain);
  learnerMicSilentGain.connect(learnerMicContext.destination);
  learnerMicProcessor.onaudioprocess = event => {
    const input = event.inputBuffer.getChannelData(0);
    const pcm = downsamplePcm16(input, learnerMicContext.sampleRate, 16000);
    if (!pcm.length) return;
    const copy = new Int16Array(pcm.length);
    copy.set(pcm);
    learnerPcmChunks.push(copy);
    learnerRecordedSamples += copy.length;
  };
  await learnerMicContext.resume();
  if (practiceRecordStart) practiceRecordStart.disabled = true;
  if (practiceRecordStop) practiceRecordStop.disabled = false;
  setLearnerRecordStatus("正在录音…停止后会把 16 kHz 单声道 PCM 交给当前 ASR，再做转写一致度评分。");
  learnerRecordingTimeout = setTimeout(() => {
    stopAndAssessLearnerRecording().catch(error => setLearnerRecordStatus(`自动停止失败：${error.message}`));
  }, 45000);
}

function renderLearnerAssessment(assessment) {
  if (!assessment || !practiceAssessmentResult) return;
  practiceAssessmentResult.replaceChildren();
  const score = assessment.score || {};
  const summary = document.createElement("div");
  summary.textContent = `ASR：${assessment.transcript || "—"} · 自动分数=${Number(score.score || 0).toFixed(3)} · ${score.outcome || "—"}`;
  practiceAssessmentResult.append(summary);
  const note = document.createElement("div");
  note.textContent = "注意：这是 transcript accuracy，不是 pronunciation / accent / prosody 分数。";
  practiceAssessmentResult.append(note);
  if (assessment.assessment_id) {
    const play = document.createElement("button");
    play.type = "button";
    play.textContent = "播放我的录音";
    play.addEventListener("click", () => {
      new Audio(`/api/v1/practice/assessments/${encodeURIComponent(assessment.assessment_id)}/audio`).play()
        .catch(error => setLearnerRecordStatus(`录音播放失败：${error.message}`));
    });
    practiceAssessmentResult.append(play);
  }
}

async function stopAndAssessLearnerRecording() {
  if (!activePracticeRun) throw new Error("当前没有活动练习");
  if (!learnerMicContext) throw new Error("当前没有正在进行的录音");
  const runId = activePracticeRun.run_id;
  await cleanupLearnerRecorder();
  const pcm = combineLearnerPcmChunks();
  if (!pcm.length) throw new Error("没有采集到麦克风 PCM");
  setLearnerRecordStatus(`正在转写并评分… ${(pcm.length / 16000).toFixed(1)} 秒`);
  const params = new URLSearchParams({ sample_rate: "16000", channels: "1", format: "pcm_s16le" });
  const response = await fetch(`/api/v1/practice/runs/${encodeURIComponent(runId)}/learner-audio?${params}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: pcm.buffer,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  activePracticeAssessment = body.assessment;
  if (practiceResponseText && activePracticeAssessment?.transcript) {
    practiceResponseText.value = activePracticeAssessment.transcript;
  }
  if (practiceAutoComplete) practiceAutoComplete.disabled = false;
  renderLearnerAssessment(activePracticeAssessment);
  setLearnerRecordStatus("录音已保存并完成 ASR/自动评分；你可以按自动评分完成，也可以用下方人工评分覆盖。 ");
}

async function revealPracticeChannel(channel) {
  if (!activePracticeRun) return;
  const response = await fetch(`/api/v1/practice/runs/${encodeURIComponent(activePracticeRun.run_id)}/reveal`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ channel }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  activePracticeRun = body.run;
  renderPracticeRun(activePracticeRun, activePracticeItem);
}

function renderPracticeRun(run, item) {
  if (!practiceRunOutput) return;
  practiceRunOutput.replaceChildren();
  const missing = run?.metadata?.missing_requirements || [];
  if (practiceRunnerHint) {
    practiceRunnerHint.textContent = missing.length
      ? `本配方缺少：${missing.join(", ")}。仍可查看其他可用输出。`
      : `运行中 · ${run.recipe_id} · source=${run.metadata?.source_language || "und"}`;
  }
  for (const binding of run.resolved_bindings || []) {
    if (binding.visibility === "off") continue;
    const block = document.createElement("section");
    block.className = "practice-output-channel";
    block.dataset.unavailable = binding.available ? "false" : "true";
    const meta = document.createElement("div");
    meta.className = "channel-meta";
    meta.textContent = `${binding.channel} · ${binding.renderer} · ${binding.language || "—"}`;
    block.append(meta);

    if (!binding.available) {
      const reason = document.createElement("div");
      reason.className = "channel-text";
      reason.textContent = `暂不可用：${binding.reason || "unknown"}`;
      block.append(reason);
      practiceRunOutput.append(block);
      continue;
    }

    const revealed = practiceBindingRevealed(run, binding);
    if (!revealed && binding.visibility === "peek") {
      const reveal = document.createElement("button");
      reveal.type = "button";
      reveal.textContent = `揭示 ${binding.channel}`;
      reveal.addEventListener("click", () => {
        revealPracticeChannel(binding.channel).catch((error) => setPracticeStatus(`揭示失败：${error.message}`));
      });
      block.append(reveal);
      practiceRunOutput.append(block);
      continue;
    }

    if (binding.renderer === "text" && binding.view) {
      const text = document.createElement("div");
      text.className = "channel-text";
      text.textContent = binding.view.text || "";
      block.append(text);
    } else if (binding.renderer === "original_audio" && binding.asset) {
      const play = document.createElement("button");
      play.type = "button";
      play.textContent = "播放 / 重播原声";
      play.addEventListener("click", () => {
        new Audio(practiceAudioUrl(item, binding.asset)).play().catch((error) => setPracticeStatus(`音频播放失败：${error.message}`));
      });
      block.append(play);
    } else if (binding.renderer === "speech" && binding.view) {
      const play = document.createElement("button");
      play.type = "button";
      play.textContent = `播放 / 重播 ${binding.language || ""} 语音`;
      play.addEventListener("click", () => {
        speakPracticeBinding(binding).catch((error) => setPracticeStatus(`语音输出失败：${error.message}`));
      });
      block.append(play);
    } else if (binding.renderer === "export" && binding.view && binding.export?.endpoint) {
      const text = document.createElement("div");
      text.className = "channel-text";
      text.textContent = binding.view.text || "";
      block.append(text);
      for (const fmt of binding.export.formats || ["txt"]) {
        const link = document.createElement("a");
        link.className = "button-like";
        const params = new URLSearchParams({ language: binding.language || binding.view.language || "", format: fmt });
        link.href = `${binding.export.endpoint}?${params.toString()}`;
        link.download = "";
        link.textContent = `导出 ${String(fmt).toUpperCase()}`;
        block.append(link);
      }
    }
    practiceRunOutput.append(block);
  }
  if (practiceRunActions) practiceRunActions.hidden = false;
}

async function startPracticeRun() {
  if (!activePracticeItem) throw new Error("请先从练习库选择一条语料");
  const payload = {
    recipe_id: practiceRecipeSelect?.value || "reverse_reconstruction",
    language_slots: {
      prompt: practicePromptLanguage?.value || practiceSourceLanguage(activePracticeItem),
      answer: practiceAnswerLanguage?.value || practiceSourceLanguage(activePracticeItem),
      calibration: practiceCalibrationLanguage?.value || practiceSourceLanguage(activePracticeItem),
    },
    renderer_overrides: {
      prompt: practicePromptRenderer?.value || "text",
      answer: practiceAnswerRenderer?.value || "text",
      source_answer: practiceAnswerRenderer?.value || "text",
      calibration: practiceCalibrationRenderer?.value || "text",
    },
  };
  const response = await fetch(`/api/v1/practice/items/${encodeURIComponent(activePracticeItem.practice_id)}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  activePracticeRun = body.run;
  activePracticeAssessment = null;
  if (practiceRecordStart) practiceRecordStart.disabled = false;
  if (practiceRecordStop) practiceRecordStop.disabled = true;
  if (practiceAutoComplete) practiceAutoComplete.disabled = true;
  if (practiceAssessmentResult) practiceAssessmentResult.replaceChildren();
  renderPracticeRun(activePracticeRun, activePracticeItem);
}

async function completePracticeRun(score, outcome) {
  if (!activePracticeRun) throw new Error("还没有开始练习");
  const response = await fetch(`/api/v1/practice/runs/${encodeURIComponent(activePracticeRun.run_id)}/complete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      score,
      outcome,
      response_text: practiceResponseText?.value || null,
      assessment_id: activePracticeAssessment?.assessment_id || null,
    }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  activePracticeRun = body.run;
  const effectiveOutcome = body.assessment?.completion?.outcome ?? outcome;
  const effectiveScore = body.assessment?.completion?.score ?? score;
  setPracticeStatus(`已记录 ${activePracticeRun.recipe_id}：${effectiveOutcome || "completed"}`);
  if (practiceRunnerHint) practiceRunnerHint.textContent = `本轮已完成 · ${effectiveOutcome || "completed"} · score=${effectiveScore ?? "—"}`;
  if (practiceRecordStart) practiceRecordStart.disabled = true;
  if (practiceRecordStop) practiceRecordStop.disabled = true;
  if (practiceAutoComplete) practiceAutoComplete.disabled = true;
  if (practiceRunActions) practiceRunActions.hidden = true;
  await loadPracticeLibrary();
}

async function abandonPracticeRun() {
  await cleanupLearnerRecorder();
  activePracticeAssessment = null;
  if (!activePracticeRun) {
    closePracticeRunner();
    return;
  }
  const response = await fetch(`/api/v1/practice/runs/${encodeURIComponent(activePracticeRun.run_id)}`, { method: "DELETE" });
  if (!response.ok && response.status !== 404) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `HTTP ${response.status}`);
  }
  activePracticeRun = null;
  if (practiceRunOutput) practiceRunOutput.replaceChildren();
  if (practiceRunActions) practiceRunActions.hidden = true;
  if (practiceRunnerHint) practiceRunnerHint.textContent = "本轮已放弃；可以重新选择配方开始。";
}

function hasActiveMedia() {
  return Boolean(sessionId || localObjectUrl || (currentSourceKind !== "none" && video.src));
}

function selectedLanguageConfig() {
  const selected = sourceLanguageSelect.value || "auto";
  if (selected === "auto" || selected === "auto_lock") {
    return { source_mode: selected, source_language: null };
  }
  return { source_mode: "fixed", source_language: selected };
}

function currentExplicitSourceLanguage() {
  const config = selectedLanguageConfig();
  return config.source_mode === "fixed" ? config.source_language : null;
}

function subtitleUnitId(cue) {
  return `subtitle:${localSubtitleTrack?.id || "none"}:${cue.index}`;
}

function updateSubtitleSourceNote() {
  if (!subtitleSourceNote) return;
  const strong = subtitleSourceNote.querySelector("strong");
  const small = subtitleSourceNote.querySelector("small");
  if (!localSubtitleTrack) {
    if (strong) strong.textContent = "字幕轨";
    if (small) small.textContent = "尚未加载；可只翻译现成字幕而关闭语音识别。";
    return;
  }
  if (strong) strong.textContent = `字幕轨 · ${localSubtitleTrack.fileName}`;
  if (small) {
    small.textContent = `${localSubtitleTrack.format.toUpperCase()} · ${localSubtitleTrack.cues.length} cues · 按当前播放时间激活`;
  }
}

function associationForUnit(unitId) {
  const associationId = associationByUnit.get(unitId);
  return associationId ? mediaAssociations.get(associationId) : null;
}

function isFusionSuppressedUnit(unitId) {
  const group = associationForUnit(unitId);
  const preferred = group?.preferred_unit_id;
  return Boolean(preferred && preferred !== unitId && captionState.has(preferred));
}

function applyMediaAssociation(group) {
  if (!group?.association_id) return;
  const previous = mediaAssociations.get(group.association_id);
  for (const unitId of previous?.member_unit_ids || []) {
    if (associationByUnit.get(unitId) === group.association_id) associationByUnit.delete(unitId);
  }
  mediaAssociations.set(group.association_id, group);
  for (const unitId of group.member_unit_ids || []) associationByUnit.set(unitId, group.association_id);

  for (const unitId of group.member_unit_ids || []) {
    const cue = captionState.get(unitId);
    if (cue) cue._fusionSuppressed = Boolean(group.preferred_unit_id && unitId !== group.preferred_unit_id);
  }
  const preferredCue = captionState.get(group.preferred_unit_id);
  if (preferredCue) {
    preferredCue._fusionSuppressed = false;
    latestSourceCueId = preferredCue.cue_id;
    if (effectiveCaptionMode() === "original" && !captionPresentationTimer) {
      activeCueId = preferredCue.cue_id;
      renderCaption(preferredCue, { lagSentences: 0 });
    }
  }
  scheduleCaptionSweep(20);
}

function mediaUnitToCompatCue(unit) {
  if (!unit?.unit_id) return null;
  const target = targetLanguageSelect.value || "zh-Hans";
  const variant = unit.translations?.[target] || null;
  return {
    cue_id: unit.unit_id,
    revision: unit.revision ?? 0,
    stability: unit.stability || "final",
    original_text: unit.text || "",
    source_language: unit.source_language || "auto",
    language_probability: unit.language_probability ?? 1,
    language_mode: unit.language_mode || "single",
    start_audio_ms: unit.temporal?.start_ms ?? 0,
    end_audio_ms: unit.temporal?.end_ms ?? 0,
    translated_text: variant?.text || null,
    translation_backend: variant?.backend || null,
    translation_route: variant?.route || [],
    _mediaOrigin: unit.origin_kind || "unknown",
    _mediaModality: unit.modality || "text",
  };
}

function removeCompatMediaUnit(unitId) {
  const cue = captionState.get(unitId);
  if (cue) cue._removed = true;
  captionState.delete(unitId);
  const finalIndex = finalCueOrder.indexOf(unitId);
  if (finalIndex >= 0) finalCueOrder.splice(finalIndex, 1);
  for (let index = lateTranslationQueue.length - 1; index >= 0; index -= 1) {
    if (lateTranslationQueue[index] === unitId) lateTranslationQueue.splice(index, 1);
  }
  if (activeCueId === unitId || latestSourceCueId === unitId) {
    activeCueId = null;
    latestSourceCueId = null;
    captionOverlay.hidden = true;
  }
}

async function ingestSubtitleCue(cue, { active = true } = {}) {
  if (!languageSessionId || !languageTextIngestUrl || !localSubtitleTrack) return;
  const unitId = subtitleUnitId(cue);
  const response = await fetch(languageTextIngestUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      unit_id: unitId,
      revision: 1,
      stability: "final",
      text: cue.text,
      source_language: currentExplicitSourceLanguage(),
      language_probability: currentExplicitSourceLanguage() ? 1 : null,
      language_mode: "single",
      modality: "subtitle",
      origin_kind: "subtitle_track",
      temporal: {
        domain: "media",
        start_ms: cue.startMs,
        end_ms: cue.endMs,
      },
      track_id: localSubtitleTrack.id,
      metadata: {
        file_name: localSubtitleTrack.fileName,
        format: localSubtitleTrack.format,
        sidecar: true,
      },
      translate: true,
      active,
    }),
  });
  if (!response.ok && response.status !== 409) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Subtitle ingest HTTP ${response.status}`);
  }
}

async function removeSubtitleUnit(unitId) {
  if (!languageSessionId || !languageTextIngestUrl) return;
  await fetch(`${languageTextIngestUrl}/${encodeURIComponent(unitId)}`, {
    method: "DELETE",
  }).catch(() => {});
}

async function syncLocalSubtitleCues() {
  if (video.seeking) return;
  if (!localSubtitleTrack || !subtitlePipelineEnabled.checked || !languageSessionId || !languageTextIngestUrl) return;
  const generation = ++subtitleSyncGeneration;
  const nowMs = Math.round((Number(video.currentTime) || 0) * 1000);
  const prefetchEndMs = nowMs + 15000;
  const nextIds = new Set();
  const newlyActive = [];
  const toPrefetch = [];

  for (const cue of localSubtitleTrack.cues) {
    const unitId = subtitleUnitId(cue);
    if (cue.startMs <= nowMs + 80 && cue.endMs > nowMs - 80) {
      nextIds.add(unitId);
      if (!activeSubtitleUnitIds.has(unitId)) newlyActive.push(cue);
      continue;
    }
    if (
      cue.startMs > nowMs + 80 &&
      cue.startMs <= prefetchEndMs &&
      !prefetchedSubtitleUnitIds.has(unitId)
    ) {
      toPrefetch.push(cue);
    }
  }

  const removed = [...activeSubtitleUnitIds].filter((unitId) => !nextIds.has(unitId));
  for (const unitId of removed) {
    activeSubtitleUnitIds.delete(unitId);
    removeCompatMediaUnit(unitId);
    removeSubtitleUnit(unitId).catch(() => {});
  }

  for (const cue of toPrefetch) {
    if (generation !== subtitleSyncGeneration) return;
    const unitId = subtitleUnitId(cue);
    prefetchedSubtitleUnitIds.add(unitId);
    ingestSubtitleCue(cue, { active: false }).catch(() => {
      prefetchedSubtitleUnitIds.delete(unitId);
    });
  }

  for (const cue of newlyActive) {
    if (generation !== subtitleSyncGeneration) return;
    const unitId = subtitleUnitId(cue);
    activeSubtitleUnitIds.add(unitId);
    prefetchedSubtitleUnitIds.add(unitId);
    ingestSubtitleCue(cue, { active: true }).catch((error) => {
      activeSubtitleUnitIds.delete(unitId);
      setLanguageStatus(`字幕轨送入失败：${error.message}`);
    });
  }
}

async function loadSubtitleFile(file) {
  if (!file) return;
  if (!window.MediaBridgeSubtitles?.parse) throw new Error("字幕解析器未加载");
  const text = await file.text();
  const parsed = window.MediaBridgeSubtitles.parse(file.name, text);
  if (!parsed.cues.length) throw new Error("没有解析到有效字幕 Cue");
  localSubtitleTrack = {
    id: crypto.randomUUID ? crypto.randomUUID() : `track-${Date.now()}`,
    fileName: file.name,
    format: parsed.format,
    cues: parsed.cues,
    mediaLabel: currentSourceLabel || null,
  };
  activeSubtitleUnitIds.clear();
  prefetchedSubtitleUnitIds.clear();
  subtitlePipelineEnabled.checked = true;
  localStorage.setItem("jp-dtt-subtitle-pipeline-enabled", "true");
  updateSubtitleSourceNote();
  setLanguageStatus(`已加载字幕轨：${file.name}（${parsed.cues.length} cues）`);
  if (hasActiveMedia()) {
    await stopLanguageSession();
    await startLanguageSession();
    await syncLocalSubtitleCues();
  }
}

function clearLocalSubtitleTrack() {
  localSubtitleTrack = null;
  activeSubtitleUnitIds.clear();
  prefetchedSubtitleUnitIds.clear();
  ++subtitleSyncGeneration;
  subtitlePipelineEnabled.checked = false;
  localStorage.setItem("jp-dtt-subtitle-pipeline-enabled", "false");
  updateSubtitleSourceNote();
}

function layerVisible(kind, now = Date.now()) {
  const select = kind === "original" ? originalVisibilitySelect : translationVisibilitySelect;
  const mode = select.value;
  if (mode === "always") return true;
  if (mode === "off") return false;
  return kind === "original" ? now < peekOriginalUntil : now < peekTranslationUntil;
}

function effectiveCaptionMode(now = Date.now()) {
  if (!languageEnabled.checked) return "none";
  const original = layerVisible("original", now);
  const translation = layerVisible("translation", now);
  if (original && translation) return "bilingual";
  if (original) return "original";
  if (translation) return "translation";
  return "none";
}

function refreshCaptionVisibility() {
  const mode = effectiveCaptionMode();
  if (mode === "none") {
    captionOverlay.hidden = true;
    return;
  }
  showCurrentCaptionImmediately();
  if (mode !== "original") pumpCaptionPresentation();
}

function peekCaptionLayer(kind, durationMs = 3200) {
  const now = Date.now();
  if (kind === "original") peekOriginalUntil = now + durationMs;
  else peekTranslationUntil = now + durationMs;
  refreshCaptionVisibility();
  clearTimeout(peekTimer);
  peekTimer = setTimeout(() => {
    peekTimer = null;
    refreshCaptionVisibility();
  }, durationMs + 30);
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  const rounded = Math.max(0, Math.round(seconds));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

function currentBufferedRange() {
  const time = video.currentTime;
  for (let index = 0; index < video.buffered.length; index += 1) {
    const start = video.buffered.start(index);
    const end = video.buffered.end(index);
    if (time >= start - 0.25 && time <= end + 0.25) {
      return { start, end };
    }
  }
  return null;
}

function getLiveTarget() {
  const hlsTarget = hls?.liveSyncPosition;
  if (Number.isFinite(hlsTarget)) {
    lastKnownLiveTarget = hlsTarget;
    return hlsTarget;
  }
  if (video.seekable.length > 0) {
    const end = video.seekable.end(video.seekable.length - 1);
    lastKnownLiveTarget = Math.max(0, end - 1.5);
    return lastKnownLiveTarget;
  }
  return lastKnownLiveTarget;
}

function updateTimeShiftStatus() {}

async function loadHealth() {
  try {
    const response = await fetch("/api/v1/health");
    const data = await response.json();
    document.querySelector("#health").textContent = `${data.status} · ${data.version}`;
  } catch {
    document.querySelector("#health").textContent = "后端不可达";
  }
}

async function loadLanguageRuntime() {
  try {
    const response = await fetch("/api/v1/language/status");
    languageRuntime = await response.json();
    document.querySelector("#language-debug").textContent = JSON.stringify(
      languageRuntime,
      null,
      2,
    );

    if (!languageRuntime.enabled) {
      languageEnabled.disabled = true;
      languageEnabled.checked = false;
      captionOverlay.hidden = true;
      setLanguageStatus("后端已禁用语言辅助");
      return;
    }

    // This checkbox controls presentation only. Compute availability must not
    // tear down the browser audio/VAD session; the VM keeps feeding audio and
    // later cues resume when the host server returns.
    languageEnabled.disabled = false;
    const configured = languageRuntime.translation.configured || [];
    if (!languageRuntime.asr.available) {
      const reason = languageRuntime.asr.dependency_error || "宿主机语言算力离线";
      setLanguageStatus(reason);
    } else if (configured.length > 0) {
      setLanguageStatus(`后台 ASR 可用；翻译链：${configured.join(" → ")}`);
    } else {
      setLanguageStatus("后台 ASR 可用；未配置翻译服务，将只保留原文");
    }

    if (hasActiveMedia() && !languageSessionId) {
      startLanguageSession().catch((error) => {
        setLanguageStatus(`后台字幕会话启动等待中：${error.message}`);
      });
    }
  } catch (error) {
    setLanguageStatus(`语言状态读取失败：${error.message}`);
  }
}


function resetMetrics() {}

function clearCaptions() {
  captionState.clear();
  mediaAssociations.clear();
  associationByUnit.clear();
  finalCueOrder.length = 0;
  lateTranslationQueue.length = 0;
  captionSequence = 0;
  activeCueId = null;
  latestSourceCueId = null;
  lastPresentationWasLate = false;
  clearTimeout(captionHideTimer);
  clearTimeout(captionPresentationTimer);
  clearTimeout(captionSweepTimer);
  captionHideTimer = null;
  captionPresentationTimer = null;
  captionSweepTimer = null;
  captionOverlay.hidden = true;
  captionOriginal.textContent = "";
  captionTranslation.textContent = "";
  captionLanguage.textContent = "";
}

function closeLanguageSockets() {
  languageTextIngestUrl = null;
  languageTimelineIngestUrl = null;
  languageAudioSentSamples = 0;
  lastTimelineCalibrationProbe = null;
  clearInterval(timelineCalibrationTimer);
  timelineCalibrationTimer = null;
  if (languageAudioSocket) {
    languageAudioSocket.close();
    languageAudioSocket = null;
  }
  if (languageEventsSocket) {
    languageEventsSocket.close();
    languageEventsSocket = null;
  }
}

async function stopLanguageSession() {
  resetRealtimeSpeechPlayback("session_stop");
  const oldLanguageSessionId = languageSessionId;
  languageSessionId = null;
  activeSubtitleUnitIds.clear();
  prefetchedSubtitleUnitIds.clear();
  ++subtitleSyncGeneration;
  closeLanguageSockets();
  clearCaptions();
  if (oldLanguageSessionId) {
    await fetch(`${languageSessionApiBase}/sessions/${oldLanguageSessionId}`, {
      method: "DELETE",
      keepalive: true,
    }).catch(() => {});
  }
}

async function closeSession() {
  const oldSessionId = sessionId;
  const oldLocalObjectUrl = localObjectUrl;
  sessionId = null;
  manifestUrl = null;
  localObjectUrl = null;
  currentSourceKind = "none";
  currentSourceLabel = null;
  currentSourceId = null;
  currentSourceMetadata = {};

  await stopLanguageSession();
  if (oldLocalObjectUrl) URL.revokeObjectURL(oldLocalObjectUrl);

  video.pause();
  video.removeAttribute("src");
  video.load();
  placeholder.style.display = "grid";
  pauseResumeButton.disabled = true;
  goLiveButton.disabled = true;
  stopButton.disabled = true;
  externalButton.disabled = true;
  pauseResumeButton.textContent = "暂停";
  updateTimeShiftStatus();
  resetMetrics();
}


async function ensureAudioGraph() {
  if (audioContext) {
    if (audioContext.state === "suspended") await audioContext.resume();
    return;
  }

  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) throw new Error("浏览器不支持 Web Audio API");

  audioContext = new AudioContextClass();
  mediaSourceNode = audioContext.createMediaElementSource(video);
  audioProcessor = audioContext.createScriptProcessor(4096, 1, 1);
  silentGain = audioContext.createGain();
  playbackGain = audioContext.createGain();
  silentGain.gain.value = 0;
  playbackGain.gain.value = 1;

  mediaSourceNode.connect(playbackGain);
  playbackGain.connect(audioContext.destination);
  mediaSourceNode.connect(audioProcessor);
  audioProcessor.connect(silentGain);
  silentGain.connect(audioContext.destination);

  audioProcessor.onaudioprocess = event => {
    if (
      !languageSessionId ||
      !languageAudioSocket ||
      languageAudioSocket.readyState !== WebSocket.OPEN ||
      video.paused ||
      video.ended
    ) {
      return;
    }

    const input = event.inputBuffer.getChannelData(0);
    const pcm = downsamplePcm16(input, audioContext.sampleRate, 16000);
    if (pcm.length > 0) {
      languageAudioSocket.send(pcm.buffer);
      languageAudioSentSamples += pcm.length;
    }
  };

  await audioContext.resume();
}

function downsamplePcm16(input, inputRate, outputRate) {
  if (outputRate > inputRate) return new Int16Array(0);
  const ratio = inputRate / outputRate;
  const outputLength = Math.max(1, Math.floor(input.length / ratio));
  const output = new Int16Array(outputLength);
  let inputOffset = 0;

  for (let outputOffset = 0; outputOffset < outputLength; outputOffset += 1) {
    const nextInputOffset = Math.min(
      input.length,
      Math.round((outputOffset + 1) * ratio),
    );
    let sum = 0;
    let count = 0;
    for (let index = inputOffset; index < nextInputOffset; index += 1) {
      sum += input[index];
      count += 1;
    }
    const sample = count > 0 ? sum / count : 0;
    output[outputOffset] = Math.max(-1, Math.min(1, sample)) * 0x7fff;
    inputOffset = nextInputOffset;
  }
  return output;
}

async function sampleTimelineCalibration() {
  if (
    !languageSessionId ||
    !languageTimelineIngestUrl ||
    !languageAudioSocket ||
    languageAudioSocket.readyState !== WebSocket.OPEN ||
    languageAudioSocket.bufferedAmount > 65536 ||
    video.paused ||
    video.ended ||
    video.seeking
  ) return;

  const playbackRate = Number(video.playbackRate || 1);
  if (!Number.isFinite(playbackRate) || playbackRate <= 0) return;
  const captureMs = languageAudioSentSamples * 1000 / 16000;
  const mediaMs = Math.max(0, Number(video.currentTime || 0) * 1000);
  const nowWallMs = Date.now();
  let discontinuity = false;
  if (lastTimelineCalibrationProbe) {
    const captureDelta = captureMs - lastTimelineCalibrationProbe.captureMs;
    const expectedMediaDelta = captureDelta * Number(lastTimelineCalibrationProbe.playbackRate || playbackRate || 1);
    const actualMediaDelta = mediaMs - lastTimelineCalibrationProbe.mediaMs;
    if (
      captureDelta < -100 ||
      Math.abs(playbackRate - Number(lastTimelineCalibrationProbe.playbackRate || playbackRate)) > 0.02 ||
      Math.abs(actualMediaDelta - expectedMediaDelta) > 1100
    ) discontinuity = true;
  }
  lastTimelineCalibrationProbe = { captureMs, mediaMs, playbackRate };

  await fetch(languageTimelineIngestUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_domain: "capture",
      source_ms: captureMs,
      target_domain: "media",
      target_ms: mediaMs,
      observed_wall_ms: nowWallMs,
      playback_rate: playbackRate,
      discontinuity_hint: discontinuity,
      metadata: { extractor: "web_player_timeline_probe", source_kind: currentSourceKind },
    }),
  }).catch(() => {});
}

function startTimelineCalibrationProbe() {
  clearInterval(timelineCalibrationTimer);
  timelineCalibrationTimer = setInterval(() => sampleTimelineCalibration().catch(() => {}), 500);
  sampleTimelineCalibration().catch(() => {});
}

function websocketUrl(path) {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}${path}`;
}

async function startLanguageSession() {
  if (!hasActiveMedia() || languageRuntime?.enabled === false || languageSessionId) return;
  const audioEnabled = Boolean(audioPipelineEnabled.checked);
  const subtitleEnabled = Boolean(subtitlePipelineEnabled.checked && localSubtitleTrack);
  if (!audioEnabled && !subtitleEnabled) {
    setLanguageStatus("请至少启用一个内容来源：语音识别或字幕轨");
    return;
  }
  try {
    if (audioEnabled) await ensureAudioGraph();
    setLanguageStatus("正在创建多媒体语言会话…");
    const languageConfig = selectedLanguageConfig();
    const payload = {
      source: {
        kind: currentSourceKind === "local" ? "local_media" : (currentSourceKind || "generic_media"),
        id: currentSourceId || sessionId,
        label: currentSourceLabel || "media",
        metadata: currentSourceMetadata,
        index_mode: (() => {
          const requested = corpusIndexMode?.value || "auto";
          if (requested !== "auto") return requested;
          return currentSourceKind === "local" ? "library" : "session";
        })(),
        capabilities: currentSourceKind === "local"
          ? { audio: true, video: true, subtitle_tracks: Boolean(localSubtitleTrack), timeline: true }
          : { audio: true, video: true, subtitle_tracks: Boolean(localSubtitleTrack), timeline: true },
      },
      languages: {
        ...languageConfig,
        targets: [...new Set([
          targetLanguageSelect.value || "zh-Hans",
          ...(interpretationEnabled.checked ? [interpretationLanguage.value || "zh-Hans"] : []),
        ])],
      },
      pipelines: {
        audio_speech: audioEnabled,
        subtitle_tracks: subtitleEnabled,
        visual_text: false,
      },
    };
    languageSessionApiBase = "/api/v1/media";
    const response = await fetch(`${languageSessionApiBase}/sessions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);

    languageSessionId = body.session_id;
    if (interpretationEnabled.checked) {
      await configureRealtimeInterpretation(languageSessionId);
    }
    languageTextIngestUrl = body.text_ingest_url || null;
    languageTimelineIngestUrl = body.timeline_ingest_url || null;
    languageAudioSentSamples = 0;
    lastTimelineCalibrationProbe = null;
    languageEventsSocket = new WebSocket(websocketUrl(body.events_websocket_url));
    if (audioEnabled && body.audio_websocket_url) {
      languageAudioSocket = new WebSocket(websocketUrl(body.audio_websocket_url));
    }

    languageEventsSocket.onopen = () => {
      if (subtitleEnabled) syncLocalSubtitleCues().catch(() => {});
    };
    languageEventsSocket.onmessage = event => {
      const message = JSON.parse(event.data);
      handleLanguageEvent(message);
    };
    languageEventsSocket.onerror = () => {
      setLanguageStatus("字幕事件连接异常；媒体播放不受影响");
    };
    languageEventsSocket.onclose = () => {
      if (languageSessionId) setLanguageStatus("字幕事件连接已关闭");
    };

    if (languageAudioSocket) {
      languageAudioSocket.onopen = () => {
        startTimelineCalibrationProbe();
        const parts = ["语音识别"];
        if (subtitleEnabled) parts.push("字幕轨");
        setLanguageStatus(
          `${parts.join(" + ")} 后台运行中${languageEnabled.checked ? "" : "；字幕层总开关关闭"}`,
        );
      };
      languageAudioSocket.onmessage = event => {
        try {
          const payload = JSON.parse(event.data);
          if (payload.type === "media.audio.backpressure" && payload.dropped) {
            languageAudioSentSamples = Math.max(0, languageAudioSentSamples - Math.floor(Number(payload.dropped_bytes || 0) / 2));
          }
        } catch {}
      };
      languageAudioSocket.onerror = () => {
        setLanguageStatus("音频上传连接异常；其他媒体文本通道不受影响");
      };
    } else {
      setLanguageStatus("字幕轨翻译会话运行中；未启用语音识别");
    }
  } catch (error) {
    setLanguageStatus(`语言辅助启动失败：${error.message}`);
    await stopLanguageSession();
  }
}

function sendLanguageReset(reason) {
  resetRealtimeSpeechPlayback(reason);
  languageAudioSentSamples = 0;
  lastTimelineCalibrationProbe = null;
  activeSubtitleUnitIds.clear();
  prefetchedSubtitleUnitIds.clear();
  ++subtitleSyncGeneration;
  if (
    languageAudioSocket &&
    languageAudioSocket.readyState === WebSocket.OPEN
  ) {
    languageAudioSocket.send(JSON.stringify({ type: "reset", reason }));
  } else if (languageSessionId) {
    fetch(`${languageSessionApiBase}/sessions/${languageSessionId}/reset?reason=${encodeURIComponent(reason)}`, {
      method: "POST",
    }).catch(() => {});
  }
  clearCaptions();
}

function restoreCaptionSnapshot(message) {
  const finals = Array.isArray(message.final_cues) ? message.final_cues : [];
  for (const cue of finals) upsertCaption(cue);
  if (message.active_cue) upsertCaption(message.active_cue);
  if (languageEnabled.checked) showCurrentCaptionImmediately();
}

function latestCaptionCue() {
  const direct = latestSourceCueId ? captionState.get(latestSourceCueId) : null;
  if (direct?.original_text) return direct;
  return [...captionState.values()]
    .filter((cue) => cue?.original_text)
    .sort((left, right) => {
      const leftTime = Number(left.end_audio_ms || left._receivedAt || 0);
      const rightTime = Number(right.end_audio_ms || right._receivedAt || 0);
      if (leftTime !== rightTime) return leftTime - rightTime;
      return Number(left.revision || 0) - Number(right.revision || 0);
    })
    .at(-1) || null;
}

function showCurrentCaptionImmediately() {
  const cue = latestCaptionCue();
  if (!cue) {
    captionOverlay.hidden = true;
    return;
  }
  activeCueId = cue.cue_id;
  renderCaption(cue, { preview: cue.stability !== "final", lagSentences: 0 });
}

function pruneCaptionBuffer(now = Date.now()) {
  const cutoff = now - CAPTION_BUFFER_WINDOW_MS;
  while (finalCueOrder.length > CAPTION_BUFFER_MAX) {
    const cueId = finalCueOrder.shift();
    if (cueId !== latestSourceCueId) captionState.delete(cueId);
  }
  while (finalCueOrder.length) {
    const cueId = finalCueOrder[0];
    const cue = captionState.get(cueId);
    if (!cue || Number(cue._receivedAt || now) >= cutoff) break;
    finalCueOrder.shift();
    if (cueId !== latestSourceCueId) captionState.delete(cueId);
  }
  while (lateTranslationQueue.length > CAPTION_BUFFER_MAX) {
    lateTranslationQueue.shift();
  }
}


async function loadInterpretationCapabilities() {
  const response = await fetch("/api/v1/interpretation/capabilities");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  interpretationCapabilities = body;
  if (interpretationAdvisor) {
    const previous = localStorage.getItem("jp-dtt-interpretation-advisor")
      || body.default_semantic_advisor_id
      || "builtin-heuristic-v1";
    const advisors = Array.isArray(body.semantic_advisors) ? body.semantic_advisors : [];
    if (advisors.length) {
      interpretationAdvisor.replaceChildren(...advisors.map((advisor) => {
        const option = document.createElement("option");
        option.value = advisor.advisor_id;
        option.textContent = advisor.display_name || advisor.advisor_id;
        return option;
      }));
    }
    if ([...interpretationAdvisor.options].some((option) => option.value === previous)) {
      interpretationAdvisor.value = previous;
    }
    if (interpretationShadowAdvisor) {
      const shadowPrevious = localStorage.getItem("jp-dtt-interpretation-shadow-advisor") || "builtin-trajectory-v1";
      const shadowOptions = [Object.assign(document.createElement("option"), { value: "", textContent: "关闭" })];
      for (const advisor of advisors) {
        const option = document.createElement("option");
        option.value = advisor.advisor_id;
        option.textContent = `${advisor.display_name || advisor.advisor_id} · shadow`;
        shadowOptions.push(option);
      }
      interpretationShadowAdvisor.replaceChildren(...shadowOptions);
      if ([...interpretationShadowAdvisor.options].some((option) => option.value === shadowPrevious)) {
        interpretationShadowAdvisor.value = shadowPrevious;
      }
    }
  }
  return body;
}

async function configureRealtimeInterpretation(sessionId) {
  const response = await fetch(`/api/v1/interpretation/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      enabled: true,
      target_language: interpretationLanguage.value || "zh-Hans",
      commit_policy: interpretationPolicy.value || "stable_phrase",
      semantic_advisor_id: interpretationAdvisor?.value || "builtin-heuristic-v1",
      semantic_advisor_min_score: 0.72,
      semantic_shadow_advisor_ids: (interpretationShadowAdvisor?.value && interpretationShadowAdvisor.value !== interpretationAdvisor?.value) ? [interpretationShadowAdvisor.value] : [],
      semantic_shadow_min_score: 0.72,
      commit_delay_ms: 220,
      max_lag_ms: 8000,
      queue_max: 8,
      overflow_policy: "drop_oldest",
      original_audio_mode: interpretationAudioMode.value || "duck",
      ducking_gain: 0.18,
      speed: 1.0,
      response_format: "mp3",
    }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Interpretation HTTP ${response.status}`);
  return body;
}


async function showInterpretationShadowReport() {
  if (!languageSessionId) {
    setLanguageStatus("当前没有活动 Media Session");
    return;
  }
  const response = await fetch(`/api/v1/interpretation/sessions/${encodeURIComponent(languageSessionId)}/shadow?limit=20`);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Shadow HTTP ${response.status}`);
  const rows = Object.entries(body.summary || {}).map(([advisorId, stats]) => {
    const rate = stats.validated_rate == null ? "-" : `${(Number(stats.validated_rate) * 100).toFixed(1)}%`;
    const lead = stats.avg_lead_ms_vs_active == null ? "-" : `${Number(stats.avg_lead_ms_vs_active).toFixed(1)}ms`;
    const finalLead = stats.avg_lead_ms_to_final == null ? "-" : `${Number(stats.avg_lead_ms_to_final).toFixed(1)}ms`;
    return `${advisorId}: accepted=${stats.accepted} validated=${stats.validated} would_diverge=${stats.would_diverge} valid_rate=${rate} lead_vs_active=${lead} lead_to_final=${finalLead}`;
  });
  interpretationShadowSummary.hidden = false;
  interpretationShadowSummary.textContent = rows.length ? rows.join("\n") : "当前会话尚无 Shadow Advisor 样本。";
}

async function acknowledgeRealtimeSpeech(commit, state, error = null) {
  if (!languageSessionId || !commit?.commit_id) return;
  await fetch(`/api/v1/interpretation/sessions/${encodeURIComponent(languageSessionId)}/ack`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ commit_id: commit.commit_id, state, error }),
  }).catch(() => {});
}

function setOriginalAudioForInterpretation(commit, speaking) {
  if (!playbackGain || !audioContext) return;
  const routing = commit?.audio_routing || {};
  const mode = routing.original_audio_mode || "duck";
  let target = 1;
  if (speaking && mode === "mute") target = 0;
  else if (speaking && mode === "duck") target = Math.max(0, Math.min(1, Number(routing.ducking_gain ?? 0.18)));
  const now = audioContext.currentTime;
  playbackGain.gain.cancelScheduledValues(now);
  playbackGain.gain.setTargetAtTime(target, now, speaking ? 0.035 : 0.08);
}

function enqueueRealtimeSpeech(commit) {
  if (!commit?.text || !interpretationEnabled.checked) return;
  realtimeSpeechQueue.push(commit);
  while (realtimeSpeechQueue.length > 8) {
    const dropped = realtimeSpeechQueue.shift();
    acknowledgeRealtimeSpeech(dropped, "dropped", "client_queue_overflow");
  }
  pumpRealtimeSpeechQueue().catch((error) => setLanguageStatus(`同传语音播放失败：${error.message}`));
}

function resetRealtimeSpeechPlayback(reason = "reset") {
  realtimeSpeechQueue = [];
  activeRealtimeSpeechAudio?.pause?.();
  if (activeRealtimeSpeechAudio?._objectUrl) URL.revokeObjectURL(activeRealtimeSpeechAudio._objectUrl);
  activeRealtimeSpeechAudio = null;
  window.speechSynthesis?.cancel?.();
  realtimeSpeechPlaying = false;
  setOriginalAudioForInterpretation(null, false);
}

function speakRealtimeWithBrowser(commit) {
  return new Promise((resolve, reject) => {
    if (!("speechSynthesis" in window) || typeof SpeechSynthesisUtterance === "undefined") {
      reject(new Error("browser speechSynthesis unavailable"));
      return;
    }
    const utterance = new SpeechSynthesisUtterance(String(commit.text || ""));
    utterance.lang = browserSpeechLanguage(commit.language);
    utterance.rate = Number(commit.speech?.speed || 1);
    const voices = window.speechSynthesis.getVoices?.() || [];
    const requestedVoice = String(commit.speech?.voice || "").trim();
    if (requestedVoice) utterance.voice = voices.find((voice) => voice.name === requestedVoice) || null;
    if (!utterance.voice) {
      const exact = voices.find((voice) => String(voice.lang || "").toLowerCase() === utterance.lang.toLowerCase());
      const base = utterance.lang.split("-")[0].toLowerCase();
      utterance.voice = exact || voices.find((voice) => String(voice.lang || "").toLowerCase().startsWith(base)) || null;
    }
    utterance.onend = () => resolve();
    utterance.onerror = (event) => reject(new Error(event.error || "speechSynthesis failed"));
    window.speechSynthesis.speak(utterance);
  });
}

async function playRealtimeCommit(commit) {
  await acknowledgeRealtimeSpeech(commit, "started");
  setOriginalAudioForInterpretation(commit, true);
  try {
    if (commit.speech?.server_speech_available) {
      try {
        const response = await fetch(commit.speech.synthesize_url || "/api/v1/speech/synthesize", {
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
        audio._objectUrl = url;
        activeRealtimeSpeechAudio = audio;
        await new Promise((resolve, reject) => {
          audio.addEventListener("ended", resolve, { once: true });
          audio.addEventListener("error", () => reject(new Error("TTS audio playback failed")), { once: true });
          audio.play().catch(reject);
        });
        URL.revokeObjectURL(url);
        if (activeRealtimeSpeechAudio === audio) activeRealtimeSpeechAudio = null;
      } catch (error) {
        await speakRealtimeWithBrowser(commit);
      }
    } else {
      await speakRealtimeWithBrowser(commit);
    }
    await acknowledgeRealtimeSpeech(commit, "ended");
  } catch (error) {
    await acknowledgeRealtimeSpeech(commit, "failed", String(error?.message || error));
    throw error;
  } finally {
    setOriginalAudioForInterpretation(commit, false);
  }
}

async function pumpRealtimeSpeechQueue() {
  if (realtimeSpeechPlaying) return;
  realtimeSpeechPlaying = true;
  try {
    while (realtimeSpeechQueue.length && interpretationEnabled.checked) {
      const commit = realtimeSpeechQueue.shift();
      await playRealtimeCommit(commit);
    }
  } finally {
    realtimeSpeechPlaying = false;
    setOriginalAudioForInterpretation(null, false);
  }
}

function handleLanguageEvent(message) {
  if (message.type === "media.ready") {
    const enabled = [];
    if (message.pipelines?.audio_speech) enabled.push("Audio/ASR");
    if (message.pipelines?.subtitle_tracks) enabled.push("Subtitle Text");
    setLanguageStatus(`Media Session 已连接：${enabled.join(" + ") || "Translation"}`);
    return;
  }
  if (message.type === "media.snapshot") {
    for (const association of message.associations || []) applyMediaAssociation(association);
    for (const unit of message.active_units || []) {
      if (unit?.origin_kind !== "asr") {
        const cue = mediaUnitToCompatCue(unit);
        if (cue) upsertCaption(cue);
      }
    }
    return;
  }
  if (message.type === "media.association.upsert") {
    applyMediaAssociation(message.association);
    return;
  }
  if (message.type === "media.text.upsert") {
    if (message.unit?.origin_kind !== "asr" && message.unit?.metadata?.active !== false) {
      const cue = mediaUnitToCompatCue(message.unit);
      if (cue) upsertCaption(cue);
    }
    return;
  }
  if (message.type === "media.text.remove") {
    removeCompatMediaUnit(message.unit_id);
    return;
  }
  if (message.type === "media.translation") {
    const cue = captionState.get(message.unit_id);
    if (cue && cue._mediaOrigin !== "asr") {
      applyTranslation({
        cue_id: message.unit_id,
        revision: message.revision,
        translated_text: message.translation?.text || "",
        translation_backend: message.translation?.backend || "unknown",
        translation_route: message.translation?.route || [],
      });
    }
    return;
  }
  if (message.type === "media.translation_unavailable") {
    const cue = captionState.get(message.unit_id);
    if (cue?._mediaOrigin !== "asr") {
      setLanguageStatus("字幕原文已接入；本句翻译尚未返回或后端暂不可用");
    }
    return;
  }
  if (message.type === "media.speech.commit") {
    enqueueRealtimeSpeech(message.commit);
    return;
  }
  if (message.type === "media.speech.dropped") {
    setLanguageStatus(`同传语音已丢弃积压句：${message.reason || "queue"}`);
    return;
  }
  if (message.type === "media.speech.reset") {
    resetRealtimeSpeechPlayback(message.reason || "timeline_reset");
    return;
  }
  if (message.type === "language.ready") {
    setLanguageStatus("多语 ASR 已连接");
    return;
  }
  if (message.type === "caption.snapshot") {
    restoreCaptionSnapshot(message);
    return;
  }
  if (message.type === "language.timeline_reset") {
    clearCaptions();
    return;
  }
  if (message.type === "caption.upsert") {
    upsertCaption(message.cue);
    return;
  }
  if (message.type === "caption.translation") {
    applyTranslation(message);
    return;
  }
  if (message.type === "caption.translation_unavailable") {
    setLanguageStatus("原文字幕运行中；本句翻译尚未返回或后端暂不可用");
    return;
  }
  if (message.type === "language.compute_offline") {
    setLanguageStatus("宿主机语言算力离线；视频继续，后台会话等待自动恢复");
    return;
  }
  if (message.type === "language.compute_auth_error") {
    setLanguageStatus(String(message.message || "宿主机已连通，但双端 JP-DTT Token 不一致"));
    return;
  }
  if (message.type === "language.compute_access_denied") {
    setLanguageStatus(String(message.message || "宿主机已连通，但 VM 来源 IP 不在 Worker 白名单中"));
    return;
  }
  if (message.type === "language.error") {
    const text = String(message.message || "");
    if (/invalid JP-DTT token|Token 不一致/i.test(text)) {
      setLanguageStatus("宿主机已连通，但双端 JP-DTT Token 不一致；请使用相同 Token 重启两端");
    } else if (/source IP is not allowed|来源 IP/i.test(text)) {
      setLanguageStatus("宿主机已连通，但 VM 来源 IP 不在 Worker 白名单中");
    } else if (/timed out|未在线|loading|预热/i.test(text)) {
      setLanguageStatus("语言模型正在准备或恢复；视频播放不受影响");
    } else {
      setLanguageStatus(`${message.stage || "语言"}异常：${text}`);
    }
  }
}

function scheduleCaptionSweep(delayMs = 180) {
  clearTimeout(captionSweepTimer);
  captionSweepTimer = setTimeout(() => {
    captionSweepTimer = null;
    pumpCaptionPresentation();
  }, Math.max(20, delayMs));
}

function upsertCaption(incoming) {
  const existing = captionState.get(incoming.cue_id);
  if (existing && Number(existing.revision) > Number(incoming.revision)) return;

  const cue = { ...existing, ...incoming };
  cue._receivedAt = Date.now();
  cue._fusionSuppressed = isFusionSuppressedUnit(cue.cue_id);
  if (!cue._fusionSuppressed) latestSourceCueId = cue.cue_id;
  if (cue.stability === "final" && !cue._sequence) {
    cue._sequence = ++captionSequence;
    cue._finalReceivedAt = Date.now();
    cue._translationDeadline = Date.now() + TRANSLATION_WAIT_MS;
    cue._presented = false;
    cue._translationPresented = false;
    cue._lateQueued = false;
    finalCueOrder.push(cue.cue_id);
  }
  captionState.set(cue.cue_id, cue);
  pruneCaptionBuffer(cue._receivedAt);

  if (cue._fusionSuppressed) {
    scheduleCaptionSweep();
    return;
  }

  const mode = effectiveCaptionMode();
  if (mode === "original") {
    activeCueId = cue.cue_id;
    renderCaption(cue, { lagSentences: 0 });
    clearTimeout(captionHideTimer);
    if (cue.stability === "final") {
      captionHideTimer = setTimeout(() => {
        if (activeCueId === cue.cue_id) captionOverlay.hidden = true;
      }, 5500);
    }
    return;
  }

  // In bilingual/translation mode, partial text remains a low-latency preview
  // only while no paired translated cue is being presented.
  if (cue.stability === "partial" && !captionPresentationTimer) {
    activeCueId = cue.cue_id;
    renderCaption(cue, { preview: true, lagSentences: 0 });
  } else if (cue.stability === "final" && !captionPresentationTimer) {
    // Show the latest original immediately while waiting for its paired Chinese.
    activeCueId = cue.cue_id;
    renderCaption(cue, { preview: true, lagSentences: 0 });
  }

  scheduleCaptionSweep();
}

function applyTranslation(message) {
  const cue = captionState.get(message.cue_id);
  if (!cue || cue._removed || Number(cue.revision) !== Number(message.revision)) return;

  cue.translated_text = message.translated_text;
  cue.translation_backend = message.translation_backend;
  cue.translation_route = message.translation_route;
  cue._translationReceivedAt = Date.now();
  captionState.set(cue.cue_id, cue);

  if (cue._presented && !cue._translationPresented && !cue._lateQueued) {
    cue._lateQueued = true;
    lateTranslationQueue.push(cue.cue_id);
  }

  setLanguageStatus(
    `字幕：${String(cue.source_language || "?").toUpperCase()} · 翻译：${message.translation_backend}`,
  );
  scheduleCaptionSweep(20);
}

function pendingFinalCues() {
  return finalCueOrder
    .map((cueId) => captionState.get(cueId))
    .filter((cue) => cue && cue.stability === "final" && !cue._presented && !cue._fusionSuppressed);
}

function readyFinalCues(now = Date.now()) {
  const pending = pendingFinalCues();
  const ready = [];
  for (const cue of pending) {
    if (cue.translated_text || now >= Number(cue._translationDeadline || 0)) {
      ready.push(cue);
      continue;
    }
    // Preserve sentence order. A newer translation must not jump ahead of an
    // older sentence that is still inside its normal translation wait window.
    break;
  }
  return ready;
}

function buildPresentationGroup(ready) {
  if (!ready.length) return [];
  const backlog = ready.length;
  const group = [ready[0]];
  let chars = String(ready[0].original_text || "").length;

  // During advertisements or rapid speech, show up to three already translated
  // consecutive cues together. This lets presentation catch up without losing
  // any cue or attaching Chinese to the wrong Japanese sentence.
  if (backlog >= 3) {
    for (const cue of ready.slice(1, 3)) {
      const nextChars = String(cue.original_text || "").length;
      if (chars + nextChars > 150) break;
      group.push(cue);
      chars += nextChars;
    }
  }
  return group;
}

function syntheticCueForGroup(group, late = false) {
  const languages = [...new Set(group.map((cue) => cue.source_language).filter(Boolean))];
  const original = group.map((cue) => cue.original_text || "").filter(Boolean).join("　");
  const translated = group.map((cue) => cue.translated_text || "").filter(Boolean).join("　");
  const first = group[0];
  const last = group[group.length - 1];
  return {
    cue_id: group.map((cue) => cue.cue_id).join("+"),
    revision: last.revision,
    stability: "final",
    original_text: original,
    translated_text: translated,
    source_language: languages.length === 1 ? languages[0] : "multi",
    start_audio_ms: first.start_audio_ms,
    end_audio_ms: last.end_audio_ms,
    translation_backend: last.translation_backend,
    _sequence: last._sequence,
    _latePresentation: late,
  };
}

function presentationDurationMs(group, readyBacklog, late = false) {
  const first = group[0];
  const last = group[group.length - 1];
  const audioDuration = Math.max(
    0,
    Number(last.end_audio_ms || 0) - Number(first.start_audio_ms || 0),
  );
  let duration = Math.max(PRESENTATION_MIN_MS, Math.min(PRESENTATION_MAX_MS, audioDuration * 0.78));
  if (group.length > 1 || readyBacklog >= 3) {
    duration = Math.max(900, Math.min(2600, duration * 0.62));
  }
  if (late) duration = Math.max(1200, Math.min(2600, duration));
  return duration;
}

function dequeueLateTranslation() {
  while (lateTranslationQueue.length) {
    const cueId = lateTranslationQueue.shift();
    const cue = captionState.get(cueId);
    if (!cue || !cue.translated_text || cue._translationPresented) continue;
    return cue;
  }
  return null;
}

function pumpCaptionPresentation() {
  if (["original", "none"].includes(effectiveCaptionMode())) return;
  if (captionPresentationTimer) return;

  const now = Date.now();
  const ready = readyFinalCues(now);
  let group = [];
  let late = false;

  // Alternate normal chronological captions and late translations so a burst of
  // speech cannot permanently starve Chinese that completed slightly later.
  if (!lastPresentationWasLate) {
    const lateCue = dequeueLateTranslation();
    if (lateCue) {
      group = [lateCue];
      late = true;
    }
  }
  if (!group.length && ready.length) {
    group = buildPresentationGroup(ready);
  }
  if (!group.length) {
    const lateCue = dequeueLateTranslation();
    if (lateCue) {
      group = [lateCue];
      late = true;
    }
  }

  if (!group.length) {
    const pending = pendingFinalCues();
    if (pending.length) {
      const wait = Math.max(60, Number(pending[0]._translationDeadline || now) - now + 20);
      scheduleCaptionSweep(Math.min(wait, 800));
    } else {
      clearTimeout(captionHideTimer);
      captionHideTimer = setTimeout(() => {
        if (!captionPresentationTimer) captionOverlay.hidden = true;
      }, 4500);
    }
    return;
  }

  const synthetic = syntheticCueForGroup(group, late);
  const newestSequence = captionSequence;
  const lagSentences = Math.max(0, newestSequence - Number(synthetic._sequence || newestSequence));
  activeCueId = synthetic.cue_id;
  renderCaption(synthetic, { lagSentences, late });

  for (const cue of group) {
    cue._presented = true;
    if (cue.translated_text) cue._translationPresented = true;
    captionState.set(cue.cue_id, cue);
  }
  lastPresentationWasLate = late;

  const duration = presentationDurationMs(group, ready.length, late);
  captionPresentationTimer = setTimeout(() => {
    captionPresentationTimer = null;
    pumpCaptionPresentation();
  }, duration);
}

function renderCaption(cue, options = {}) {
  const mode = effectiveCaptionMode();
  const original = cue.original_text || "";
  const translated = cue.translated_text || "";
  const lagSentences = Number(options.lagSentences || 0);
  const preview = Boolean(options.preview);
  const late = Boolean(options.late || cue._latePresentation);

  if (mode === "none") {
    captionOverlay.hidden = true;
    return;
  }

  captionOverlay.dataset.stability = preview ? "partial" : (cue.stability || "final");
  const language = String(cue.source_language || "?").toUpperCase();
  const suffix = lagSentences > 0
    ? ` · 译文滞后${lagSentences}句`
    : late
      ? " · 补译"
      : "";
  captionLanguage.textContent = `${language}${suffix}`;

  const showOriginal = mode === "original" || mode === "bilingual";
  const showTranslation = mode === "translation" || mode === "bilingual";
  captionOriginal.hidden = !showOriginal;
  captionTranslation.hidden = !showTranslation;
  captionOriginal.textContent = showOriginal ? original : "";
  captionTranslation.textContent = showTranslation ? translated : "";
  captionTranslation.dataset.lagging = String(showTranslation && (!translated || lagSentences > 0));
  captionOverlay.hidden = false;
}

async function openLocalMedia(file) {
  if (!file) return;
  if (localSubtitleTrack?.mediaLabel && localSubtitleTrack.mediaLabel !== file.name) {
    clearLocalSubtitleTrack();
  }
  const myOperation = ++operation;
  await closeSession();
  if (myOperation !== operation) return;

  try {
    currentSourceKind = "local";
    currentSourceLabel = file.name;
    currentSourceId = `local:${file.name}:${file.size}:${file.lastModified || 0}`;
    currentSourceMetadata = { file_name: file.name, size_bytes: file.size, mime_type: file.type || "unknown", last_modified: file.lastModified || null };
    if (localSubtitleTrack && !localSubtitleTrack.mediaLabel) {
      localSubtitleTrack.mediaLabel = file.name;
      updateSubtitleSourceNote();
    }
    localObjectUrl = URL.createObjectURL(file);
    video.src = localObjectUrl;
    placeholder.style.display = "none";
    setText("#current-channel", file.name);
    document.querySelector("#debug").textContent = JSON.stringify(
      {
        source: {
          kind: "local_media",
          name: file.name,
          size_bytes: file.size,
          mime_type: file.type || "unknown",
        },
        subtitle_track: localSubtitleTrack
          ? { file_name: localSubtitleTrack.fileName, format: localSubtitleTrack.format, cues: localSubtitleTrack.cues.length }
          : null,
        note: "Audio/ASR and sidecar subtitle text are independent MediaTextUnit producers. Visual-text extraction remains reserved for a later pipeline.",
      },
      null,
      2,
    );

    if (audioPipelineEnabled.checked) await ensureAudioGraph();
    await video.play().catch(() => {
      setStatus("本地媒体已加载；请点击播放器开始播放");
    });
    pauseResumeButton.disabled = false;
    stopButton.disabled = false;
    goLiveButton.disabled = true;
    externalButton.disabled = true;
    setStatus(video.paused ? "本地媒体已加载" : "本地媒体播放中");
    updateTimeShiftStatus();

    if (languageRuntime?.enabled !== false) {
      await startLanguageSession();
    }
  } catch (error) {
    setStatus(`本地媒体打开失败：${error.message}`);
    document.querySelector("#debug").textContent = String(error.stack || error);
  }
}

async function refreshDebug() {}


pauseResumeButton.addEventListener("click", () => {
  if (!hasActiveMedia()) return;
  if (video.paused) video.play().catch(() => {});
  else video.pause();
});
stopButton.addEventListener("click", async () => {
  ++operation;
  await closeSession();
  setStatus("已停止");
});

function renderCurrentStatus(body) {
  if (!currentStatusList) return;
  currentStatusList.replaceChildren();
  const summary = document.createElement("div");
  summary.className = "corpus-record-meta";
  summary.textContent = `${body.version || "?"} · ${body.summary?.total || 0} 项能力 · implementation=${JSON.stringify(body.summary?.by_implementation || {})}`;
  currentStatusList.append(summary);
  const byCategory = new Map();
  for (const cap of body.capabilities || []) {
    const category = cap.category || "other";
    if (!byCategory.has(category)) byCategory.set(category, []);
    byCategory.get(category).push(cap);
  }
  for (const [category, caps] of byCategory) {
    const section = document.createElement("section");
    section.className = "corpus-record-card";
    const title = document.createElement("strong");
    title.textContent = category;
    section.append(title);
    for (const cap of caps) {
      const row = document.createElement("div");
      row.className = "corpus-record-meta";
      const runtime = cap.runtime && Object.keys(cap.runtime).length ? ` · runtime=${JSON.stringify(cap.runtime)}` : "";
      row.textContent = `${cap.name} · ${cap.implementation} · validation=${cap.validation}${cap.since ? ` · ${cap.since}` : ""}${runtime}${cap.notes ? ` · ${cap.notes}` : ""}`;
      section.append(row);
    }
    currentStatusList.append(section);
  }
}

async function loadCurrentStatus() {
  const response = await fetch("/api/v1/system/capabilities");
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  renderCurrentStatus(body);
}

languageEnabled.addEventListener("change", async () => {
  localStorage.setItem(
    "jp-dtt-language-enabled",
    String(languageEnabled.checked),
  );
  if (!languageEnabled.checked) {
    captionOverlay.hidden = true;
    setLanguageStatus("字幕显示已隐藏；音频捕获、ASR 与翻译继续运行");
    return;
  }
  if (hasActiveMedia() && !languageSessionId) await startLanguageSession();
  showCurrentCaptionImmediately();
  setLanguageStatus("字幕显示已开启；已恢复当前字幕");
});

// captionModeSelect.addEventListener("change" legacy test boundary; v0.2 uses independent layer visibility.
function onVisibilityPolicyChanged() {
  localStorage.setItem("jp-dtt-original-visibility", originalVisibilitySelect.value);
  localStorage.setItem("jp-dtt-translation-visibility", translationVisibilitySelect.value);
  clearTimeout(captionPresentationTimer);
  captionPresentationTimer = null;
  refreshCaptionVisibility();
}

originalVisibilitySelect.addEventListener("change", onVisibilityPolicyChanged);
translationVisibilitySelect.addEventListener("change", onVisibilityPolicyChanged);
peekOriginalButton.addEventListener("click", () => peekCaptionLayer("original"));
peekTranslationButton.addEventListener("click", () => peekCaptionLayer("translation"));
corpusSearchButton?.addEventListener("click", () => searchCorpus().catch((error) => setCorpusStatus(`搜索失败：${error.message}`)));
corpusGraphBuildButton?.addEventListener("click", () => loadConceptGraph({ rebuild: true }).catch((error) => setCorpusGraphStatus(`图谱构建失败：${error.message}`)));
corpusPhraseBuildButton?.addEventListener("click", () => loadPhraseMining({ rebuild: true }).catch((error) => setCorpusPhraseStatus(`短语挖掘失败：${error.message}`)));
corpusPhraseGraphBuildButton?.addEventListener("click", () => loadPhraseSemanticGraph({ rebuild: true }).catch((error) => setCorpusPhraseGraphStatus(`短语语义图构建失败：${error.message}`)));
corpusPhraseSearchButton?.addEventListener("click", () => loadPhraseMining().catch((error) => setCorpusPhraseStatus(`短语筛选失败：${error.message}`)));
corpusPhraseSearchInput?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") loadPhraseMining().catch((error) => setCorpusPhraseStatus(`短语筛选失败：${error.message}`));
});
corpusSearchInput?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") searchCorpus().catch((error) => setCorpusStatus(`搜索失败：${error.message}`));
});
refreshCorpusButton?.addEventListener("click", () => loadCorpusMedia().catch((error) => setCorpusStatus(`媒体库加载失败：${error.message}`)));

savePracticeButton?.addEventListener("click", () => {
  saveCurrentPractice().catch((error) => setPracticeStatus(`保存失败：${error.message}`));
});
practiceCurrentButton?.addEventListener("click", () => {
  saveAndPracticeCurrent().catch((error) => setPracticeStatus(`进入练习失败：${error.message}`));
});
practiceReviewQueueButton?.addEventListener("click", () => {
  loadPracticeReviewQueue().catch((error) => setPracticeStatus(`加载复习队列失败：${error.message}`));
});
refreshPracticeButton?.addEventListener("click", () => {
  loadPracticeRecipes().catch((error) => setPracticeStatus(`练习配方加载失败：${error.message}`));
loadSpeechCapabilities().catch(() => { speechCapabilities = { server_speech_available: false }; });
loadPracticeLibrary().catch((error) => setPracticeStatus(`练习库加载失败：${error.message}`));
});
resumeFromPracticeButton?.addEventListener("click", resumeFromPractice);
practiceRunnerClose?.addEventListener("click", closePracticeRunner);
practiceRecordStart?.addEventListener("click", () => {
  startLearnerRecording().catch(error => setLearnerRecordStatus(`无法开始录音：${error.message}`));
});
practiceRecordStop?.addEventListener("click", () => {
  stopAndAssessLearnerRecording().catch(error => setLearnerRecordStatus(`转写/评分失败：${error.message}`));
});
practiceAutoComplete?.addEventListener("click", () => {
  completePracticeRun(null, null).catch(error => setLearnerRecordStatus(`自动完成失败：${error.message}`));
});

practiceRunStart?.addEventListener("click", () => {
  startPracticeRun().catch((error) => setPracticeStatus(`开始练习失败：${error.message}`));
});
practiceRunAbandon?.addEventListener("click", () => {
  abandonPracticeRun().catch((error) => setPracticeStatus(`放弃失败：${error.message}`));
});
practiceRunActions?.querySelectorAll("[data-practice-score]").forEach((button) => {
  button.addEventListener("click", () => {
    completePracticeRun(Number(button.dataset.practiceScore), button.dataset.practiceOutcome || null)
      .catch((error) => setPracticeStatus(`记录失败：${error.message}`));
  });
});
async function restartLanguageSessionForSettings() {
  localStorage.setItem("jp-dtt-source-language", sourceLanguageSelect.value);
  localStorage.setItem("jp-dtt-target-language", targetLanguageSelect.value);
  if (!hasActiveMedia()) return;
  await stopLanguageSession();
  await startLanguageSession();
}

sourceLanguageSelect.addEventListener("change", () => {
  restartLanguageSessionForSettings().catch((error) => {
    setLanguageStatus(`语言设置应用失败：${error.message}`);
  });
});
targetLanguageSelect.addEventListener("change", () => {
  restartLanguageSessionForSettings().catch((error) => {
    setLanguageStatus(`目标语言设置应用失败：${error.message}`);
  });
});

async function restartForInterpretationChange() {
  localStorage.setItem("jp-dtt-interpretation-enabled", String(interpretationEnabled.checked));
  localStorage.setItem("jp-dtt-interpretation-language", interpretationLanguage.value);
  localStorage.setItem("jp-dtt-interpretation-policy", interpretationPolicy.value);
  localStorage.setItem("jp-dtt-interpretation-advisor", interpretationAdvisor?.value || "builtin-heuristic-v1");
  localStorage.setItem("jp-dtt-interpretation-shadow-advisor", interpretationShadowAdvisor?.value || "");
  localStorage.setItem("jp-dtt-interpretation-audio-mode", interpretationAudioMode.value);
  resetRealtimeSpeechPlayback("interpretation_settings_changed");
  if (!hasActiveMedia()) return;
  await stopLanguageSession();
  await startLanguageSession();
}

for (const control of [interpretationEnabled, interpretationLanguage, interpretationPolicy, interpretationAdvisor, interpretationShadowAdvisor, interpretationAudioMode]) {
  control?.addEventListener("change", () => {
    restartForInterpretationChange().catch((error) => {
      setLanguageStatus(`同传设置应用失败：${error.message}`);
    });
  });
}

async function restartForPipelineChange() {
  localStorage.setItem("jp-dtt-audio-pipeline-enabled", String(audioPipelineEnabled.checked));
  localStorage.setItem("jp-dtt-subtitle-pipeline-enabled", String(subtitlePipelineEnabled.checked));
  if (!hasActiveMedia()) return;
  await stopLanguageSession();
  await startLanguageSession();
}

corpusIndexMode?.addEventListener("change", () => {
  localStorage.setItem("jp-dtt-corpus-index-mode", corpusIndexMode.value || "auto");
  if (!hasActiveMedia()) return;
  stopLanguageSession().then(() => startLanguageSession()).catch((error) => {
    setCorpusStatus(`Corpus 索引策略应用失败：${error.message}`);
  });
});

promoteCurrentCorpusButton?.addEventListener("click", () => {
  promoteCurrentCorpusSelection().catch((error) => setCorpusStatus(`永久保存失败：${error.message}`));
});

refreshCurrentStatusButton?.addEventListener("click", () => {
  loadCurrentStatus().catch((error) => { if (currentStatusList) currentStatusList.textContent = `状态加载失败：${error.message}`; });
});

audioPipelineEnabled.addEventListener("change", () => {
  restartForPipelineChange().catch((error) => {
    setLanguageStatus(`语音来源设置应用失败：${error.message}`);
  });
});
subtitlePipelineEnabled.addEventListener("change", () => {
  if (subtitlePipelineEnabled.checked && !localSubtitleTrack) {
    setLanguageStatus("字幕轨来源已启用，但尚未加载字幕文件");
  }
  restartForPipelineChange().catch((error) => {
    setLanguageStatus(`字幕来源设置应用失败：${error.message}`);
  });
});

openLocalButton.addEventListener("click", () => localFileInput.click());
localFileInput.addEventListener("change", () => {
  const file = localFileInput.files?.[0];
  localFileInput.value = "";
  if (file) openLocalMedia(file);
});
openSubtitleButton.addEventListener("click", () => subtitleFileInput.click());
subtitleFileInput.addEventListener("change", () => {
  const file = subtitleFileInput.files?.[0];
  subtitleFileInput.value = "";
  if (file) {
    loadSubtitleFile(file).catch((error) => {
      setLanguageStatus(`字幕文件加载失败：${error.message}`);
    });
  }
});

clearCaptionsButton.addEventListener("click", clearCaptions);

video.addEventListener("pause", () => {
  if (!hasActiveMedia() || video.ended) return;
  pauseResumeButton.textContent = "继续";
  setStatus("已暂停；后台继续拉流，缓存容量交由浏览器和可用内存决定");
});
video.addEventListener("play", () => {
  if (!hasActiveMedia()) return;
  pauseResumeButton.textContent = "暂停";
  const target = getLiveTarget();
  const delay = Number.isFinite(target)
    ? Math.max(0, target - video.currentTime)
    : 0;
  setStatus(delay > 5 ? "继续时移播放" : "播放中");
  if (audioContext?.state === "suspended") audioContext.resume().catch(() => {});
  syncLocalSubtitleCues().catch(() => {});
});
video.addEventListener("seeking", () => {
  sendLanguageReset("video_seek");
  updateTimeShiftStatus();
});
video.addEventListener("timeupdate", () => {
  updateTimeShiftStatus();
  syncLocalSubtitleCues().catch(() => {});
});
video.addEventListener("seeked", () => {
  setTimeout(() => syncLocalSubtitleCues().catch(() => {}), 80);
});
video.addEventListener("loadedmetadata", () => {
  syncLocalSubtitleCues().catch(() => {});
});
video.addEventListener("progress", updateTimeShiftStatus);

window.addEventListener("beforeunload", () => {
  if (languageSessionId) {
    fetch(`${languageSessionApiBase}/sessions/${languageSessionId}`, {
      method: "DELETE",
      keepalive: true,
    }).catch(() => {});
  }
});

loadHealth();
loadLanguageRuntime();
resetMetrics();
updateTimeShiftStatus();
setInterval(refreshDebug, 12000);
setInterval(updateTimeShiftStatus, 500);
setInterval(() => {
  if (!languageSessionId) loadLanguageRuntime();
}, 5000);

loadPracticeRecipes().catch((error) => setPracticeStatus(`练习配方加载失败：${error.message}`));
loadSpeechCapabilities().catch(() => { speechCapabilities = { server_speech_available: false }; });
loadPracticeLibrary().catch((error) => setPracticeStatus(`练习库加载失败：${error.message}`));

loadCorpusMedia().catch((error) => setCorpusStatus(`媒体库加载失败：${error.message}`));
loadCurrentStatus().catch((error) => { if (currentStatusList) currentStatusList.textContent = `状态加载失败：${error.message}`; });
loadCorpusSearchCapabilities();

loadConceptGraph().catch((error) => setCorpusGraphStatus(`图谱状态不可用：${error.message}`));

loadInterpretationCapabilities().catch(() => { interpretationCapabilities = { available: false }; });
