// SVG plots for the views Sesama's chart component does not cover: negative values, long
// daily or weekly series, and scatter. They read the same Sesama tokens, so they follow the
// light and dark themes.
//
//   plot(spec) -> HTML string; mountPlots(root) draws every plot in root and returns destroy().
//
// spec.type 'line'    series: [{ label, color, points: [[x, y], ...], markers?: bool }]
//                     x: 'time' (x = ms) | 'linear'; marks?: [{ x, y, text, above? }]; area?: bool;
//                     xDomain?: [min, max] so stacked panels share one x axis
//           'bar'     categories: [label, ...]; series: [{ label, color, values, valueLabels? }]
//                     band?: { lo, hi }; tickEvery?: n; shade?: [fromIndex, toIndex]
//           'scatter' series: [{ label, color, points: [[x, y, text?], ...] }]
// Common: height, yFormat(v), xFormat(v), yLabel, xLabel.

const specs = new Map();
let sequence = 0;

export const COLORS = {
  blue: 'var(--color-chart-primary)',
  orange: 'var(--color-type-sys)'
};

const esc = value => String(value).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

export function plot(spec) {
  const id = `ng-plot-${++sequence}`;
  specs.set(id, spec);
  const legend = spec.series.length > 1
    ? `<figcaption class="ng-legend">${spec.series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.label)}</span>`).join('')}</figcaption>`
    : '';
  return `<figure class="ng-plot" data-ng-plot="${id}" style="--plot-height:${spec.height || 260}px"><div class="ng-plot-area" role="img" aria-label="${esc(spec.label || '')}"></div>${legend}<div class="ng-tip" hidden></div></figure>`;
}

export function mountPlots(root) {
  const cleanups = [];
  for (const figure of root.querySelectorAll('[data-ng-plot]')) {
    const spec = specs.get(figure.dataset.ngPlot);
    if (!spec) continue;
    const area = figure.querySelector('.ng-plot-area');
    let state = null;
    let drawnWidth = -1;
    const render = () => {
      if (area.clientWidth === drawnWidth) return;
      drawnWidth = area.clientWidth;
      state = draw(area, spec);
    };
    // Draw now, so the first paint never waits for the observer; redraw when the width changes
    // (a plot inside a hidden tab panel has no width until its tab is opened).
    if (area.clientWidth > 0) render();
    const observer = new ResizeObserver(render);
    observer.observe(area);
    const move = event => state && hover(figure, area, spec, state, event);
    const leave = () => clearHover(figure, area);
    area.addEventListener('pointermove', move);
    area.addEventListener('pointerleave', leave);
    cleanups.push(() => {
      observer.disconnect();
      area.removeEventListener('pointermove', move);
      area.removeEventListener('pointerleave', leave);
      specs.delete(figure.dataset.ngPlot);
    });
  }
  return () => cleanups.forEach(fn => fn());
}

// ---- scales and ticks ----------------------------------------------------------------------

function niceTicks(min, max, count = 5) {
  if (min === max) { min -= 1; max += 1; }
  const raw = (max - min) / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * magnitude).find(s => s >= raw);
  const first = Math.floor(min / step) * step;
  const ticks = [];
  for (let v = first; v <= max + step * 0.999; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

function timeTicks(min, max, width) {
  const day = 86400000;
  const span = (max - min) / day;
  const room = Math.max(2, Math.floor(width / 90));
  const ticks = [];
  if (span > 900) {
    const years = Math.ceil(span / 365 / room) || 1;
    const start = new Date(min).getUTCFullYear() + 1;
    for (let y = start; Date.UTC(y, 0, 1) <= max; y += years) ticks.push([Date.UTC(y, 0, 1), String(y)]);
  } else if (span > 100) {
    const months = Math.ceil(span / 30 / room) || 1;
    const d = new Date(min);
    for (let m = d.getUTCMonth() + 1, y = d.getUTCFullYear(); Date.UTC(y, m, 1) <= max; m += months) {
      const t = new Date(Date.UTC(y, m, 1));
      ticks.push([t.getTime(), t.toLocaleDateString('en-US', { month: 'short', year: '2-digit', timeZone: 'UTC' })]);
    }
  } else {
    const days = Math.max(1, Math.ceil(span / room));
    for (let t = min; t <= max; t += days * day) {
      ticks.push([t, new Date(t).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })]);
    }
  }
  return ticks;
}

function frame(area, spec, yValues, { includeZero = false } = {}) {
  const width = Math.max(240, area.clientWidth);
  const height = spec.height || 260;
  const m = { left: 48, right: 14, top: spec.yLabel ? 28 : 12, bottom: spec.xLabel ? 44 : 26 };
  let lo = Math.min(...yValues);
  let hi = Math.max(...yValues);
  if (includeZero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
  const ticks = niceTicks(lo, hi);
  lo = ticks[0];
  hi = ticks[ticks.length - 1];
  const y = v => m.top + (hi - v) / (hi - lo) * (height - m.top - m.bottom);
  const format = spec.yFormat || (v => String(v));
  const grid = ticks.map(t => `<line class="ng-grid${t === 0 ? ' ng-zero' : ''}" x1="${m.left}" x2="${width - m.right}" y1="${y(t)}" y2="${y(t)}"/><text class="ng-tick" x="${m.left - 8}" y="${y(t)}" text-anchor="end" dominant-baseline="central">${esc(format(t))}</text>`).join('');
  const labels = (spec.yLabel ? `<text class="ng-axis-label" x="0" y="10">${esc(spec.yLabel)}</text>` : '')
    + (spec.xLabel ? `<text class="ng-axis-label" x="${(m.left + width - m.right) / 2}" y="${height - 6}" text-anchor="middle">${esc(spec.xLabel)}</text>` : '');
  return { width, height, m, y, lo, hi, grid, labels };
}

const open = f => `<svg class="ng-svg" width="${f.width}" height="${f.height}" viewBox="0 0 ${f.width} ${f.height}">`;

// ---- drawing -------------------------------------------------------------------------------

function draw(area, spec) {
  if (spec.type === 'bar') return drawBars(area, spec);
  if (spec.type === 'scatter') return drawScatter(area, spec);
  return drawLines(area, spec);
}

function drawLines(area, spec) {
  const all = spec.series.flatMap(s => s.points).filter(p => p[1] != null);
  const extra = (spec.marks || []).map(k => k.y);
  const f = frame(area, spec, [...all.map(p => p[1]), ...extra], { includeZero: spec.zero !== false });
  const xs = all.map(p => p[0]);
  const xMin = spec.xDomain?.[0] ?? Math.min(...xs);
  const xMax = spec.xDomain?.[1] ?? Math.max(...xs);
  const x = v => f.m.left + (v - xMin) / (xMax - xMin || 1) * (f.width - f.m.left - f.m.right);
  const ticks = spec.x === 'time'
    ? timeTicks(xMin, xMax, f.width)
    : niceTicks(xMin, xMax).filter(t => t >= xMin && t <= xMax).map(t => [t, (spec.xFormat || String)(t)]);
  const baseline = f.height - f.m.bottom;
  let body = '';
  spec.series.forEach((s, index) => {
    const segments = [];
    let current = [];
    for (const p of s.points) {
      if (p[1] == null) { if (current.length) segments.push(current); current = []; } else current.push(p);
    }
    if (current.length) segments.push(current);
    for (const segment of segments) {
      const d = segment.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${f.y(p[1]).toFixed(1)}`).join('');
      if (spec.area && index === 0 && segment.length > 1) {
        body += `<path d="${d}L${x(segment[segment.length - 1][0]).toFixed(1)} ${f.y(Math.max(f.lo, 0))}L${x(segment[0][0]).toFixed(1)} ${f.y(Math.max(f.lo, 0))}Z" fill="${s.color}" opacity="0.1"/>`;
      }
      body += `<path class="ng-line" d="${d}" stroke="${s.color}"/>`;
      if (s.markers) body += segment.map(p => `<circle class="ng-dot" cx="${x(p[0]).toFixed(1)}" cy="${f.y(p[1]).toFixed(1)}" r="4" fill="${s.color}"/>`).join('');
    }
  });
  const marks = (spec.marks || []).map(k => {
    const anchor = x(k.x) > f.width * 0.7 ? 'end' : 'start';
    const dx = k.above ? 0 : anchor === 'end' ? -8 : 8;
    const dy = k.above ? -14 : 0;
    return `<circle class="ng-dot" cx="${x(k.x)}" cy="${f.y(k.y)}" r="4" fill="${k.color || spec.series[0].color}"/><text class="ng-mark" x="${x(k.x) + dx}" y="${f.y(k.y) + dy}" text-anchor="${anchor}" dominant-baseline="central">${esc(k.text)}</text>`;
  }).join('');
  const xAxis = ticks.map(([t, label]) => `<text class="ng-tick" x="${x(t)}" y="${baseline + 16}" text-anchor="middle">${esc(label)}</text>`).join('');
  area.innerHTML = `${open(f)}${f.grid}${xAxis}${f.labels}${body}${marks}<line class="ng-cross" y1="${f.m.top}" y2="${baseline}" visibility="hidden"/><g class="ng-focus"></g></svg>`;
  return { f, x, xMin, xMax };
}

function drawBars(area, spec) {
  const values = spec.series.flatMap(s => s.values).filter(v => v != null);
  if (spec.band) values.push(spec.band.lo, spec.band.hi);
  const f = frame(area, spec, values, { includeZero: true });
  const n = spec.categories.length;
  const inner = f.width - f.m.left - f.m.right;
  const slot = inner / n;
  const groups = spec.series.length;
  const thickness = Math.max(1, Math.min(24, (slot * 0.7 - 2 * (groups - 1)) / groups));
  const groupWidth = groups * thickness + (groups - 1) * 2;
  const center = i => f.m.left + slot * (i + 0.5);
  const zero = f.y(0);
  let body = '';
  if (spec.shade) {
    const [from, to] = spec.shade;
    body += `<rect class="ng-shade" x="${f.m.left + slot * from}" y="${f.m.top}" width="${slot * (to - from + 1)}" height="${f.height - f.m.top - f.m.bottom}"/>`;
  }
  if (spec.band) {
    body += `<rect class="ng-band" x="${f.m.left}" y="${f.y(spec.band.hi)}" width="${inner}" height="${f.y(spec.band.lo) - f.y(spec.band.hi)}"/>`;
  }
  spec.series.forEach((s, g) => {
    s.values.forEach((v, i) => {
      if (v == null) return;
      const left = center(i) - groupWidth / 2 + g * (thickness + 2);
      const top = Math.min(f.y(v), zero);
      const h = Math.abs(f.y(v) - zero);
      const r = Math.min(4, thickness / 2, h);
      const up = v >= 0;
      const d = up
        ? `M${left} ${zero}V${top + r}Q${left} ${top} ${left + r} ${top}H${left + thickness - r}Q${left + thickness} ${top} ${left + thickness} ${top + r}V${zero}Z`
        : `M${left} ${zero}V${top + h - r}Q${left} ${top + h} ${left + r} ${top + h}H${left + thickness - r}Q${left + thickness} ${top + h} ${left + thickness} ${top + h - r}V${zero}Z`;
      body += `<path d="${d}" fill="${s.color}" data-i="${i}"/>`;
      if (s.valueLabels?.includes(i)) {
        body += `<text class="ng-mark" x="${left + thickness / 2}" y="${up ? top - 8 : top + h + 10}" text-anchor="middle" dominant-baseline="central">${esc((spec.yFormat || String)(v))}</text>`;
      }
    });
  });
  const every = spec.tickEvery || Math.max(1, Math.ceil(n / Math.max(2, Math.floor(inner / 70))));
  const baseline = f.height - f.m.bottom;
  const xAxis = spec.categories.map((label, i) => (i % every === 0
    ? `<text class="ng-tick" x="${center(i)}" y="${baseline + 16}" text-anchor="middle">${esc(label)}</text>` : '')).join('');
  area.innerHTML = `${open(f)}${f.grid}${xAxis}${f.labels}${body}<g class="ng-focus"></g></svg>`;
  return { f, center, slot };
}

function drawScatter(area, spec) {
  const all = spec.series.flatMap(s => s.points);
  const f = frame(area, spec, all.map(p => p[1]), { includeZero: true });
  const xTicks = niceTicks(Math.min(0, ...all.map(p => p[0])), Math.max(0, ...all.map(p => p[0])), 6);
  const xMin = xTicks[0];
  const xMax = xTicks[xTicks.length - 1];
  const x = v => f.m.left + (v - xMin) / (xMax - xMin) * (f.width - f.m.left - f.m.right);
  const baseline = f.height - f.m.bottom;
  const xFormat = spec.xFormat || String;
  const xAxis = xTicks.map(t => `<text class="ng-tick" x="${x(t)}" y="${baseline + 16}" text-anchor="middle">${esc(xFormat(t))}</text>`).join('')
    + `<line class="ng-grid ng-zero" x1="${x(0)}" x2="${x(0)}" y1="${f.m.top}" y2="${baseline}"/>`;
  const dots = spec.series.map(s => s.points.map(p => `<circle class="ng-scatter" cx="${x(p[0]).toFixed(1)}" cy="${f.y(p[1]).toFixed(1)}" r="3.5" fill="${s.color}"/>`).join('')).join('');
  area.innerHTML = `${open(f)}${f.grid}${xAxis}${f.labels}${dots}<g class="ng-focus"></g></svg>`;
  return { f, x };
}

// ---- hover ---------------------------------------------------------------------------------

function showTip(figure, area, html, px, py) {
  const tip = figure.querySelector('.ng-tip');
  tip.innerHTML = html;
  tip.hidden = false;
  const box = area.getBoundingClientRect();
  const left = px + 14 + tip.offsetWidth > box.width ? px - 14 - tip.offsetWidth : px + 14;
  tip.style.transform = `translate(${Math.max(0, left)}px, ${Math.max(0, py - tip.offsetHeight / 2)}px)`;
}

function clearHover(figure, area) {
  figure.querySelector('.ng-tip').hidden = true;
  const focus = area.querySelector('.ng-focus');
  if (focus) focus.innerHTML = '';
  area.querySelector('.ng-cross')?.setAttribute('visibility', 'hidden');
}

const row = (color, label, value) => `<div class="ng-tip-row"><i style="background:${color}"></i><span>${esc(label)}</span><b>${esc(value)}</b></div>`;

function hover(figure, area, spec, state, event) {
  const box = area.getBoundingClientRect();
  const px = event.clientX - box.left;
  const py = event.clientY - box.top;
  const focus = area.querySelector('.ng-focus');
  const yFormat = spec.yFormat || String;
  if (spec.type === 'bar') {
    const i = Math.floor((px - state.f.m.left) / state.slot);
    if (i < 0 || i >= spec.categories.length) return clearHover(figure, area);
    focus.innerHTML = `<rect class="ng-hover-slot" x="${state.f.m.left + state.slot * i}" y="${state.f.m.top}" width="${state.slot}" height="${state.f.height - state.f.m.top - state.f.m.bottom}"/>`;
    const title = spec.tipTitle ? spec.tipTitle(i) : spec.categories[i];
    return showTip(figure, area, `<div class="ng-tip-title">${esc(title)}</div>` + spec.series.map(s => row(s.color, s.label, s.values[i] == null ? 'no data' : yFormat(s.values[i]))).join(''), px, py);
  }
  if (spec.type === 'scatter') {
    let best = null;
    for (const s of spec.series) {
      for (const p of s.points) {
        const d = Math.hypot(state.x(p[0]) - px, state.f.y(p[1]) - py);
        if (!best || d < best.d) best = { d, p, s };
      }
    }
    if (!best || best.d > 28) return clearHover(figure, area);
    focus.innerHTML = `<circle class="ng-dot" cx="${state.x(best.p[0])}" cy="${state.f.y(best.p[1])}" r="6" fill="${best.s.color}"/>`;
    return showTip(figure, area, `<div class="ng-tip-title">${esc(best.p[2] || best.s.label)}</div>${row(best.s.color, spec.xLabel || 'x', (spec.xFormat || String)(best.p[0]))}${row(best.s.color, spec.yLabel || 'y', yFormat(best.p[1]))}`, px, py);
  }
  const xValue = state.xMin + (px - state.f.m.left) / (state.f.width - state.f.m.left - state.f.m.right) * (state.xMax - state.xMin);
  const nearest = spec.series.map(s => {
    let hit = null;
    for (const p of s.points) {
      if (p[1] == null) continue;
      if (!hit || Math.abs(p[0] - xValue) < Math.abs(hit[0] - xValue)) hit = p;
    }
    return { s, p: hit };
  }).filter(n => n.p);
  if (!nearest.length) return clearHover(figure, area);
  const anchor = nearest.reduce((a, b) => (Math.abs(a.p[0] - xValue) <= Math.abs(b.p[0] - xValue) ? a : b)).p[0];
  const shown = nearest.filter(n => Math.abs(n.p[0] - anchor) <= (spec.snap ?? 0));
  const cross = area.querySelector('.ng-cross');
  cross.setAttribute('x1', state.x(anchor));
  cross.setAttribute('x2', state.x(anchor));
  cross.setAttribute('visibility', 'visible');
  focus.innerHTML = shown.map(n => `<circle class="ng-dot" cx="${state.x(n.p[0])}" cy="${state.f.y(n.p[1])}" r="4" fill="${n.s.color}"/>`).join('');
  const title = spec.x === 'time'
    ? new Date(anchor).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' })
    : (spec.xFormat || String)(anchor);
  showTip(figure, area, `<div class="ng-tip-title">${esc(title)}</div>` + shown.map(n => row(n.s.color, n.s.label, yFormat(n.p[1]))).join(''), state.x(anchor), py);
}
