(() => {
  if (globalThis.__MEDIA_BRIDGE_TIMELINE_PROBE__) return;
  globalThis.__MEDIA_BRIDGE_TIMELINE_PROBE__ = true;

  const mediaIds = new WeakMap();
  let mediaSequence = 0;
  const state = {
    enabled: false,
    timer: null,
    last: null,
  };

  function mediaKey(media) {
    if (!mediaIds.has(media)) mediaIds.set(media, `media-${++mediaSequence}`);
    return mediaIds.get(media);
  }

  function visibleArea(media) {
    const rect = media.getBoundingClientRect?.();
    if (!rect || rect.width <= 1 || rect.height <= 1) return 0;
    const left = Math.max(0, rect.left);
    const right = Math.min(innerWidth, rect.right);
    const top = Math.max(0, rect.top);
    const bottom = Math.min(innerHeight, rect.bottom);
    return Math.max(0, right - left) * Math.max(0, bottom - top);
  }

  function primaryMedia() {
    const candidates = [...document.querySelectorAll("video, audio")]
      .filter((media) => Number.isFinite(Number(media.currentTime)))
      .map((media) => ({
        media,
        playing: !media.paused && !media.ended && !media.seeking && Number(media.readyState || 0) >= 2,
        area: visibleArea(media),
      }));
    candidates.sort((a, b) => Number(b.playing) - Number(a.playing) || b.area - a.area);
    return candidates[0]?.media || null;
  }

  async function sample() {
    if (!state.enabled) return;
    const media = primaryMedia();
    if (!media || media.paused || media.ended || media.seeking || Number(media.readyState || 0) < 2) return;
    const playbackRate = Number(media.playbackRate || 1);
    if (!Number.isFinite(playbackRate) || playbackRate <= 0) return;

    const now = Date.now();
    const mediaMs = Math.max(0, Number(media.currentTime || 0) * 1000);
    const key = mediaKey(media);
    let discontinuity = false;
    if (state.last) {
      if (state.last.key !== key || Math.abs(playbackRate - Number(state.last.playbackRate || playbackRate)) > 0.02) {
        discontinuity = true;
      } else {
        const wallDelta = Math.max(0, now - state.last.wallMs);
        const expected = wallDelta * Number(state.last.playbackRate || playbackRate || 1);
        const actual = mediaMs - state.last.mediaMs;
        if (Math.abs(actual - expected) > 1100) discontinuity = true;
      }
    }

    const payload = {
      media_ms: mediaMs,
      observed_wall_ms: now,
      playback_rate: playbackRate,
      discontinuity_hint: discontinuity,
      metadata: {
        media_key: key,
        paused: Boolean(media.paused),
        duration_ms: Number.isFinite(Number(media.duration)) ? Number(media.duration) * 1000 : null,
        ready_state: Number(media.readyState || 0),
      },
    };
    state.last = { key, wallMs: now, mediaMs, playbackRate };
    await chrome.runtime.sendMessage({ type: "mediabridge.extractor.timeline.sample", sample: payload }).catch(() => {});
  }

  function start({ resync = false } = {}) {
    if (resync) state.last = null;
    if (!state.timer) state.timer = setInterval(sample, 500);
    sample();
  }

  function stop() {
    clearInterval(state.timer);
    state.timer = null;
    state.last = null;
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message?.type !== "mediabridge.timeline.state") return;
    state.enabled = Boolean(message.enabled);
    if (state.enabled) start({ resync: Boolean(message.resync) });
    else stop();
  });
})();
