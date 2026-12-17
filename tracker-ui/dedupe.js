/* Dedupe for the auto-tracker's proposals: a minute of the day is counted once, whichever source logged it
   first (timers, hand entries, earlier auto-logs, backfills). Same rules as the auto-tracker's
   own dedupe: every timed entry covers its span evenly (its minutes over
   its span, at most 1 a minute) and at most one minute per minute can be logged in total; new work
   keeps only the share of its own density that's still free. Entries without times (date + minutes)
   can't be placed, so those for the SAME venture that day count as already covering that much. */
(function (root) {
  function norm(spans, lo, hi) {
    lo = lo === undefined ? -Infinity : lo; hi = hi === undefined ? Infinity : hi;
    const xs = (spans || []).map(s => [Math.max(+s[0], lo), Math.min(+s[1], hi)])
      .filter(s => isFinite(s[0]) && isFinite(s[1]) && s[1] > s[0]).sort((a, b) => a[0] - b[0]);
    const out = [];
    for (const s of xs) { const l = out[out.length - 1]; if (l && s[0] <= l[1]) l[1] = Math.max(l[1], s[1]); else out.push([s[0], s[1]]); }
    return out;
  }
  /* item = {date, minutes, spans:[[a,b]] | startedAt/endedAt}; entries = tracker entries.
     opts.ventureId: the venture it'll be filed under. Returns {minutes, covered}. */
  function dedupe(item, entries, opts) {
    opts = opts || {};
    const raw = Math.max(0, Math.round(+item.minutes || 0));
    const spans = norm(item.spans && item.spans.length ? item.spans : [[item.startedAt, item.endedAt]]);
    const total = spans.reduce((n, s) => n + (s[1] - s[0]), 0);
    const covers = []; let untimed = 0;
    for (const e of entries || []) {
      if (!e || (opts.skip && opts.skip(e))) continue;
      const s = +e.startedAt, t = +e.endedAt, m = +e.minutes || 0;
      const segs = Array.isArray(e.segments) ? norm(e.segments) : [];
      if (segs.length) { // exact stretches: the entry's minutes sit only in them
        const L = segs.reduce((n, x) => n + (x[1] - x[0]), 0), d = Math.max(0, Math.min(1, m / (L / 60000)));
        segs.forEach(x => covers.push({ a: x[0], b: x[1], d }));
      } else if (isFinite(s) && isFinite(t) && t > s) covers.push({ a: s, b: t, d: Math.max(0, Math.min(1, m / ((t - s) / 60000))) });
      else if (item.date && e.date === item.date && opts.ventureId && e.ventureId === opts.ventureId) untimed += m;
    }
    let free = raw;
    if (total > 0 && raw > 0) {
      const d = Math.min(1, raw / (total / 60000));
      const cuts = new Set();
      spans.forEach(s => { cuts.add(s[0]); cuts.add(s[1]); });
      covers.forEach(c => { cuts.add(c.a); cuts.add(c.b); });
      const pts = [...cuts].sort((x, y) => x - y);
      let ms = 0;
      for (let i = 0; i + 1 < pts.length; i++) {
        const a = pts[i], b = pts[i + 1], mid = (a + b) / 2;
        if (!spans.some(s => mid > s[0] && mid < s[1])) continue;
        const used = covers.reduce((n, c) => n + (mid > c.a && mid < c.b ? c.d : 0), 0);
        ms += (b - a) * Math.min(d, Math.max(0, 1 - used));
      }
      free = Math.min(raw, ms / 60000);
    }
    free = Math.max(0, free - untimed);
    const minutes = Math.min(raw, Math.round(free));
    return { minutes, covered: raw - minutes };
  }
  const api = { dedupe, norm };
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.TrackerDedupe = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
