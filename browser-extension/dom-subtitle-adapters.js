(() => {
  if (globalThis.MediaBridgeDomSubtitleAdapters) return;

  const registry = [];
  const elementIds = new WeakMap();
  let sequence = 0;

  function normalizeText(value) {
    return String(value || "")
      .replace(/[\u200b\u200c\u200d\ufeff]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function elementKey(element) {
    if (!elementIds.has(element)) elementIds.set(element, `el-${++sequence}`);
    return elementIds.get(element);
  }

  function rectArea(rect) {
    return Math.max(0, rect.width) * Math.max(0, rect.height);
  }

  function intersectionArea(a, b) {
    const left = Math.max(a.left, b.left);
    const right = Math.min(a.right, b.right);
    const top = Math.max(a.top, b.top);
    const bottom = Math.min(a.bottom, b.bottom);
    if (right <= left || bottom <= top) return 0;
    return (right - left) * (bottom - top);
  }

  function isVisible(element, rect) {
    if (!rect || rect.width < 2 || rect.height < 2) return false;
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") return false;
    if (Number(style.opacity || 1) <= 0.02) return false;
    return true;
  }

  function semanticHint(element) {
    const attrs = [
      element.id,
      element.className,
      element.getAttribute?.("role"),
      element.getAttribute?.("aria-label"),
      element.getAttribute?.("data-purpose"),
      element.getAttribute?.("data-testid"),
    ].map((value) => typeof value === "string" ? value : "").join(" ").toLowerCase();
    let score = 0;
    if (/caption|subtitle|sub-title|timed.?text|closed.?caption|\bcc\b/.test(attrs)) score += 5;
    if (element.hasAttribute?.("aria-live")) score += 1;
    return score;
  }

  function mediaContextFor(rect, mediaElements) {
    let best = null;
    let bestRatio = 0;
    mediaElements.forEach((media, index) => {
      const mediaRect = media.getBoundingClientRect();
      if (mediaRect.width < 32 || mediaRect.height < 32) return;
      const overlap = intersectionArea(rect, mediaRect);
      const ratio = overlap / Math.max(1, Math.min(rectArea(rect), rectArea(mediaRect)));
      if (ratio > bestRatio) {
        bestRatio = ratio;
        best = { media, mediaIndex: index, mediaRect, overlapRatio: ratio };
      }
    });
    return best;
  }

  function scoreCandidate(element, rect, mediaContext, text) {
    let score = semanticHint(element);
    const style = getComputedStyle(element);
    if (mediaContext?.overlapRatio > 0.25) score += 5;
    if (mediaContext) {
      const mr = mediaContext.mediaRect;
      const centerX = rect.left + rect.width / 2;
      const centerY = rect.top + rect.height / 2;
      if (centerX >= mr.left && centerX <= mr.right && centerY >= mr.top + mr.height * 0.35 && centerY <= mr.bottom) score += 2;
    } else if (rect.top > innerHeight * 0.45) {
      score += 1;
    }
    if (["absolute", "fixed"].includes(style.position)) score += 1;
    if (style.textAlign === "center") score += 1;
    if (text.length <= 220) score += 1;
    return score;
  }

  function genericCollect(documentRoot) {
    const selector = [
      '[class*="caption" i]', '[class*="subtitle" i]', '[id*="caption" i]', '[id*="subtitle" i]',
      '[data-purpose*="caption" i]', '[data-testid*="caption" i]', '[aria-live="polite"]', '[aria-live="assertive"]',
    ].join(",");
    const mediaElements = [...documentRoot.querySelectorAll("video, audio")];
    const candidates = [...documentRoot.querySelectorAll(selector)].slice(0, 400);
    const observations = [];

    for (const element of candidates) {
      if (!(element instanceof Element)) continue;
      if (element.closest?.("#jp-dtt-mediabridge-overlay-host")) continue;
      if (element.matches?.("input,textarea,select,button,[contenteditable='true']")) continue;
      const text = normalizeText(element.innerText || element.textContent);
      if (!text || text.length > 600) continue;
      const rect = element.getBoundingClientRect();
      if (!isVisible(element, rect)) continue;
      const mediaContext = mediaContextFor(rect, mediaElements);
      const score = scoreCandidate(element, rect, mediaContext, text);
      // Without a media overlap we demand a very strong semantic hint. This
      // keeps generic aria-live regions, chat panels and notifications out.
      const threshold = mediaContext ? 7 : 9;
      if (score < threshold) continue;

      observations.push({
        key: `generic:${elementKey(element)}`,
        adapterId: "generic_dom_caption",
        text,
        language: null,
        mediaTimeMs: Number.isFinite(mediaContext?.media?.currentTime)
          ? Math.max(0, Math.round(mediaContext.media.currentTime * 1000))
          : null,
        rect: {
          x: rect.left,
          y: rect.top,
          width: rect.width,
          height: rect.height,
          viewportWidth: innerWidth,
          viewportHeight: innerHeight,
        },
        metadata: {
          score,
          media_index: mediaContext?.mediaIndex ?? null,
          semantic_hint: semanticHint(element),
        },
      });
    }

    observations.sort((a, b) => Number(b.metadata.score || 0) - Number(a.metadata.score || 0));
    const unique = [];
    const seen = new Set();
    for (const item of observations) {
      const dedupe = `${item.metadata.media_index ?? "viewport"}:${item.text}`;
      if (seen.has(dedupe)) continue;
      seen.add(dedupe);
      unique.push(item);
      if (unique.length >= 4) break;
    }
    return unique;
  }

  function register(adapter) {
    if (!adapter || typeof adapter.id !== "string" || typeof adapter.collect !== "function") {
      throw new TypeError("MediaBridge DOM subtitle adapter requires id and collect()");
    }
    if (registry.some((item) => item.id === adapter.id)) return;
    registry.push(adapter);
  }

  function collect(documentRoot = document) {
    const output = [];
    for (const adapter of registry) {
      try {
        if (typeof adapter.matches === "function" && !adapter.matches(location)) continue;
        const items = adapter.collect(documentRoot) || [];
        for (const item of items) {
          if (!item?.text || !item?.key) continue;
          output.push({ ...item, adapterId: item.adapterId || adapter.id });
        }
      } catch {
        // A broken site adapter must never disable the generic extractor.
      }
    }
    return output;
  }

  register({
    id: "generic_dom_caption",
    matches: () => true,
    collect: genericCollect,
  });

  globalThis.MediaBridgeDomSubtitleAdapters = {
    register,
    collect,
    list: () => registry.map((item) => item.id),
    normalizeText,
  };
})();
