(() => {
  function stripBom(text) {
    return String(text || "").replace(/^\uFEFF/, "");
  }

  function parseClock(value) {
    const raw = String(value || "").trim().replace(',', '.');
    const parts = raw.split(':');
    if (parts.length < 2 || parts.length > 3) return null;
    const secondsPart = Number(parts.pop());
    const minutes = Number(parts.pop());
    const hours = parts.length ? Number(parts.pop()) : 0;
    if (![hours, minutes, secondsPart].every(Number.isFinite)) return null;
    return Math.max(0, Math.round((hours * 3600 + minutes * 60 + secondsPart) * 1000));
  }

  function normalizeCue(cue, index) {
    const startMs = Math.max(0, Number(cue.startMs) || 0);
    const endMs = Math.max(startMs + 1, Number(cue.endMs) || startMs + 1);
    const text = String(cue.text || "").replace(/\r/g, "").trim();
    if (!text) return null;
    return { index, startMs, endMs, text };
  }

  function parseSrtOrVtt(text) {
    const body = stripBom(text)
      .replace(/^WEBVTT[^\n]*\n+/i, "")
      .replace(/\r\n?/g, "\n");
    const blocks = body.split(/\n{2,}/);
    const cues = [];
    for (const block of blocks) {
      const lines = block.split('\n').map((line) => line.trimEnd());
      const timingIndex = lines.findIndex((line) => line.includes('-->'));
      if (timingIndex < 0) continue;
      const match = lines[timingIndex].match(/^\s*([^\s]+)\s*-->\s*([^\s]+)(?:\s+.*)?$/);
      if (!match) continue;
      const startMs = parseClock(match[1]);
      const endMs = parseClock(match[2]);
      if (startMs == null || endMs == null) continue;
      const cue = normalizeCue(
        { startMs, endMs, text: lines.slice(timingIndex + 1).join('\n') },
        cues.length,
      );
      if (cue) cues.push(cue);
    }
    return cues;
  }

  function splitAssFields(line, count) {
    const result = [];
    let rest = line;
    for (let index = 0; index < count - 1; index += 1) {
      const comma = rest.indexOf(',');
      if (comma < 0) {
        result.push(rest);
        rest = '';
      } else {
        result.push(rest.slice(0, comma));
        rest = rest.slice(comma + 1);
      }
    }
    result.push(rest);
    return result;
  }

  function cleanAssText(value) {
    return String(value || '')
      .replace(/\{[^}]*\}/g, '')
      .replace(/\\N|\\n/g, '\n')
      .replace(/\\h/g, ' ')
      .trim();
  }

  function parseAss(text) {
    const lines = stripBom(text).replace(/\r\n?/g, '\n').split('\n');
    let inEvents = false;
    let format = [
      'Layer', 'Start', 'End', 'Style', 'Name', 'MarginL', 'MarginR', 'MarginV', 'Effect', 'Text',
    ];
    const cues = [];
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (/^\[.*\]$/.test(line)) {
        inEvents = /^\[Events\]$/i.test(line);
        continue;
      }
      if (!inEvents) continue;
      if (/^Format\s*:/i.test(line)) {
        format = line.replace(/^Format\s*:/i, '').split(',').map((part) => part.trim());
        continue;
      }
      if (!/^Dialogue\s*:/i.test(line)) continue;
      const payload = line.replace(/^Dialogue\s*:/i, '');
      const fields = splitAssFields(payload, format.length);
      const row = Object.fromEntries(format.map((name, index) => [name.toLowerCase(), fields[index] ?? '']));
      const startMs = parseClock(row.start);
      const endMs = parseClock(row.end);
      if (startMs == null || endMs == null) continue;
      const cue = normalizeCue(
        { startMs, endMs, text: cleanAssText(row.text) },
        cues.length,
      );
      if (cue) cues.push(cue);
    }
    return cues;
  }

  function detectFormat(name, text) {
    const lower = String(name || '').toLowerCase();
    if (lower.endsWith('.ass') || lower.endsWith('.ssa')) return 'ass';
    if (lower.endsWith('.vtt') || /^\uFEFF?WEBVTT/m.test(String(text || ''))) return 'vtt';
    return 'srt';
  }

  function parse(name, text) {
    const format = detectFormat(name, text);
    const cues = format === 'ass' ? parseAss(text) : parseSrtOrVtt(text);
    return { format, cues };
  }

  window.MediaBridgeSubtitles = { parse, parseClock };
})();
