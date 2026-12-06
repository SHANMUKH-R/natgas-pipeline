import { pageGrid, contentSection, card, canvas, wire, tabs, initCanvas } from '../vendor/sesama-ui/src/index.mjs';
import { icon, int, longDate, esc } from '../lib/data.mjs';

const COLUMN_X = [0, 232, 464, 696, 928];
const COLUMN_TITLES = ['Sources', 'Raw (bronze)', 'Cleaned (silver)', 'Serving (gold)', 'Use'];
const NODE = { width: 184, height: 64 };

// id, column, y, icon, title, subtitle
const NODES = [
  ['cftc', 0, 28, 'users', 'CFTC', 'Trader positions, weekly'],
  ['eia', 0, 106, 'zap', 'EIA', 'Prices and storage'],
  ['noaa', 0, 184, 'cloud-snow', 'NOAA', 'Degree days, daily'],
  ['stooq', 0, 262, 'chart-line', 'Stooq', 'Gas futures, daily'],
  ['markets', 0, 340, 'chart-pie', 'Kalshi + Polymarket', 'Odds as nested JSON'],
  ['pg_bronze', 1, 145, 'server', 'Postgres bronze', 'As published'],
  ['mongo', 1, 340, 'braces', 'MongoDB bronze', 'Raw API responses'],
  ['silver', 2, 184, 'layers-2', 'Postgres silver', 'Typed, de-duplicated'],
  ['gold_weekly', 3, 67, 'calendar', 'gold.weekly_natgas', 'One row per week'],
  ['gold_daily', 3, 184, 'clock', 'gold.daily_natgas', 'One row per day'],
  ['gold_pm', 3, 301, 'chart-bar', 'gold.pm_*', 'Forecasts, implied price'],
  ['site', 4, 184, 'laptop', 'This site', 'Reads the serving tables']
];
// from, to, stage
const EDGES = [
  ['cftc', 'pg_bronze', 'ingest'], ['eia', 'pg_bronze', 'ingest'], ['noaa', 'pg_bronze', 'ingest'],
  ['stooq', 'pg_bronze', 'ingest'], ['markets', 'mongo', 'ingest'],
  ['pg_bronze', 'silver', 'clean'], ['mongo', 'silver', 'clean'],
  ['silver', 'gold_weekly', 'integrate'], ['silver', 'gold_daily', 'integrate'], ['silver', 'gold_pm', 'integrate'],
  ['gold_weekly', 'site', 'serve'], ['gold_daily', 'site', 'serve'], ['gold_pm', 'site', 'serve']
];
const STAGES = [
  ['all', 'Whole pipeline', 'Five sources, two raw stores, one cleaned layer, four serving tables. Select a box for its tables and row counts.'],
  ['ingest', '1 Ingest', 'Python jobs fetch each source and store it as published. Tables go to Postgres, nested JSON goes to MongoDB. Running a load again skips what is already there.'],
  ['clean', '2 Clean', 'Jobs set types, remove duplicates and flatten the JSON into tables. A failed critical check stops the load and rolls it back; recoverable issues are counted and logged.'],
  ['integrate', '3 Integrate', 'SQL builds the serving tables on one shared weekly calendar. Every value is the one that was public at that Friday\'s close, so nothing is used before the market could see it.'],
  ['serve', '4 Serve', 'Analysis and this site read the serving tables only: weekly for the measurements, daily for the event views, and the two prediction-market tables.']
];

function details(snapshot) {
  const { counts, meta, weekly } = snapshot;
  const t = meta.through;
  const rows = (schema, names) => names.map(name => [`${schema}.${name}`, `${int(counts[schema][name])} rows`]);
  return {
    cftc: ['Commitments of Traders, disaggregated futures report. JSON API, weekly, natural gas and WTI crude.', [...rows('bronze', ['cftc_cot_raw']), ...rows('silver', ['cftc_cot_weekly']), ['Loaded through', longDate(t.cftc)]]],
    eia: ['Henry Hub and WTI daily spot prices and Lower 48 weekly storage, from the EIA API.', [...rows('bronze', ['eia_series_raw']), ...rows('silver', ['eia_spot_price_daily', 'eia_storage_weekly']), ['Prices through', longDate(t.eia_prices)], ['Storage through', longDate(t.eia_storage)]]],
    noaa: ['Daily heating and cooling degree days from NOAA text files: gas-weighted for the US, population-weighted for the US and four states.', [...rows('bronze', ['noaa_degree_days_raw']), ...rows('silver', ['noaa_degree_days_daily']), ['Loaded through', longDate(t.noaa)]]],
    stooq: ['Front-month natural gas futures, daily. This is the price Kalshi settles its monthly markets on.', [...rows('bronze', ['stooq_file_raw']), ...rows('silver', ['stooq_ng_futures_daily']), ['Loaded through', longDate(t.futures)]]],
    markets: ['Kalshi "close above" strike ladders and Polymarket touch markets. Nested JSON: event, then markets, then prices.', [...Object.entries(counts.mongo).filter(([, n]) => n).map(([name, n]) => [name, `${int(n)} documents`]), ['Prices through', longDate(t.prediction_markets)]]],
    pg_bronze: ['The raw layer for tabular sources. Everything is kept as text, nothing is rejected, and every record carries its source and load time.', rows('bronze', Object.keys(counts.bronze))],
    mongo: ['The raw layer for prediction-market JSON: one document per API response, with fetch time and URL.', Object.entries(counts.mongo).filter(([, n]) => n).map(([name, n]) => [name, `${int(n)} documents`])],
    silver: ['Typed, de-duplicated tables with the JSON flattened. Release dates are added here, and calendar_weekly lines every source up on the same Saturday-to-Friday week.', rows('silver', Object.keys(counts.silver))],
    gold_weekly: ['One row per week: price change, storage surprise, degree-day anomaly and hedge-fund positions, each as public at that Friday\'s close.', [['Weeks', int(weekly.length)], ['From', longDate(weekly[0].week_ending)], ['To', longDate(t.weekly_natgas)], ['Serves', 'Questions 1 and 2']]],
    gold_daily: ['One row per calendar day: Henry Hub and WTI spot price and US degree days of that day. It keeps the spikes a weekly close hides, and is keyed by the day described, not the day published.', [...rows('gold', ['daily_natgas']), ['Prices through', longDate(t.eia_prices)], ['Weather through', longDate(t.noaa)], ['Serves', 'Event views in questions 2 and 3']]],
    gold_pm: ['pm_forecast holds each market\'s probability 1, 3, 7 and 14 days before it closed, next to the result. pm_implied_price holds the month-end price implied by each Kalshi strike ladder, per day.', [...rows('gold', ['pm_forecast', 'pm_implied_price']), ['Serves', 'Question 4']]],
    site: ['This site and the analysis scripts. The site currently draws from a snapshot exported from the serving tables.', [['Snapshot taken', new Date(meta.generated_at).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })]]]
  };
}

const position = id => {
  const [, column, y] = NODES.find(node => node[0] === id);
  return { x: COLUMN_X[column], y };
};

function edge([from, to, stage], index) {
  const a = position(from);
  const b = position(to);
  const pad = 8;
  const x1 = a.x + NODE.width;
  const y1 = a.y + NODE.height / 2;
  const y2 = b.y + NODE.height / 2;
  const top = Math.min(y1, y2) - pad;
  const width = b.x - x1;
  const fy = y1 - top;
  const ty = y2 - top;
  const path = `M0 ${fy} C${width / 2} ${fy} ${width / 2} ${ty} ${width} ${ty}`;
  const dot = `<circle class="ng-flow" r="3"><animateMotion dur="2.6s" begin="${(index % 4) * 0.45}s" repeatCount="indefinite" path="${path}"/></circle>`;
  return wire({
    type: 'bezier', from: { x: 0, y: fy }, to: { x: width, y: ty }, width, height: Math.abs(y2 - y1) + pad * 2,
    attributes: `style="left:${x1}px;top:${top}px" data-stage="${stage}"`
  }).replace('</svg>', `${dot}</svg>`);
}

function node([id, column, y, iconName, title, subtitle]) {
  const body = card({ variant: 'bordered', content: `<div class="ng-node-head">${icon(iconName)}<span>${esc(title)}</span></div><p class="ng-node-sub">${esc(subtitle)}</p>` });
  return `<button type="button" class="ng-node" data-node="${id}" aria-pressed="false" style="left:${COLUMN_X[column]}px;top:${y}px;height:${NODE.height}px">${body}</button>`;
}

const STAGE_NODES = {
  ingest: ['cftc', 'eia', 'noaa', 'stooq', 'markets', 'pg_bronze', 'mongo'],
  clean: ['pg_bronze', 'mongo', 'silver'],
  integrate: ['silver', 'gold_weekly', 'gold_daily', 'gold_pm'],
  serve: ['gold_weekly', 'gold_daily', 'gold_pm', 'site']
};

function detailMarkup(id, info) {
  const [, , , , title] = NODES.find(n => n[0] === id);
  const [text, facts] = info[id];
  return contentSection({
    title,
    variant: 'bordered',
    content: `<div class="ng-detail"><p class="ng-lede">${esc(text)}</p><dl class="ng-facts">${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div>`
  });
}

export default {
  id: 'architecture',
  label: 'Architecture',
  icon: 'layers-2',
  title: 'How the data moves',
  render(snapshot) {
    const titles = COLUMN_TITLES.map((title, i) => `<span class="ng-column-title" style="left:${COLUMN_X[i]}px">${title}</span>`).join('');
    const world = `<div class="ng-world" data-stage="all">${titles}${EDGES.map(edge).join('')}${NODES.map(node).join('')}</div>`;
    const stageTabs = tabs({ variant: 'segmented', ariaLabel: 'Pipeline stage', activeTabId: 'all', tabs: STAGES.map(([id, label]) => ({ id, label })) });
    const diagram = contentSection({
      variant: 'bordered',
      content: `<div class="ng-arch"><div class="ng-tabs-row">${stageTabs}</div><p class="ng-lede" data-stage-text>${esc(STAGES[0][2])}</p>${canvas({ content: world, pan: { x: 24, y: 24 } })}</div>`
    });
    return pageGrid([
      { html: diagram, span: 12 },
      { html: `<div data-node-detail>${detailMarkup('silver', details(snapshot))}</div>`, span: 12 }
    ]);
  },
  mounted(root, snapshot) {
    const info = details(snapshot);
    const world = root.querySelector('.ng-world');
    const detail = root.querySelector('[data-node-detail]');
    const select = id => {
      for (const button of world.querySelectorAll('.ng-node')) button.setAttribute('aria-pressed', String(button.dataset.node === id));
      detail.innerHTML = detailMarkup(id, info);
    };
    const onClick = event => {
      const button = event.target.closest('.ng-node');
      if (button) select(button.dataset.node);
    };
    const onStage = event => {
      const stage = event.detail.id;
      world.dataset.stage = stage;
      for (const button of world.querySelectorAll('.ng-node')) button.toggleAttribute('data-on', STAGE_NODES[stage]?.includes(button.dataset.node) ?? false);
      for (const line of world.querySelectorAll('svg[data-sui-wire]')) line.toggleAttribute('data-on', line.dataset.stage === stage);
      root.querySelector('[data-stage-text]').textContent = STAGES.find(s => s[0] === stage)[2];
    };
    world.addEventListener('click', onClick);
    root.addEventListener('sui:tab:change', onStage);
    select('silver');
    const canvasElement = root.querySelector('[data-sui-canvas]');
    requestAnimationFrame(() => initCanvas(canvasElement).fitToContent());
    return () => {
      world.removeEventListener('click', onClick);
      root.removeEventListener('sui:tab:change', onStage);
    };
  }
};
