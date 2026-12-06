import { pageGrid, metricCard, chartSection, contentSection, card, button, table } from '../vendor/sesama-ui/src/index.mjs';
import { plot, COLORS } from '../lib/plots.mjs';
import { ms, usd, int, longDate, percent } from '../lib/data.mjs';

const QUESTIONS = [
  ['q1', 'Q1 · Storage and weather', 'How much of the weekly price change goes with storage surprises and degree days?', 'Grace'],
  ['q2', 'Q2 · Hedge funds', 'Do hedge-fund positions move before the price, after it, or neither?', 'Shanmukh'],
  ['q3', 'Q3 · Cold snaps', 'What happens to the price in a severe cold snap?', 'Grace'],
  ['q4', 'Q4 · Prediction markets', 'How accurate are Kalshi and Polymarket odds, and do they move before futures?', 'Rohan']
];
const SOURCES = [
  ['EIA spot prices', 'eia_prices', 'Henry Hub and WTI, daily'],
  ['EIA storage', 'eia_storage', 'Lower 48 working gas, weekly'],
  ['NOAA degree days', 'noaa', 'Heating and cooling, daily'],
  ['CFTC trader positions', 'cftc', 'Managed money, weekly'],
  ['Kalshi and Polymarket', 'prediction_markets', 'Daily odds per market'],
  ['Gas futures (Stooq)', 'futures', 'Front month, daily']
];

function peak(weekly, year) {
  return weekly.filter(w => w.week_ending.startsWith(year)).reduce((a, b) => (b.hh_week_high > a.hh_week_high ? b : a));
}

export default {
  id: 'overview',
  label: 'Overview',
  icon: 'house',
  title: 'What really moves natural gas prices?',
  render(snapshot) {
    const { weekly, counts, quality, meta } = snapshot;
    const last = weekly[weekly.length - 1];
    const sum = group => Object.values(group).reduce((a, b) => a + b, 0);
    const critical = quality.filter(q => q.severity === 'critical').length;
    const metrics = [
      { label: 'Henry Hub spot', value: usd(last.hh_price), change: percent((Math.exp(last.hh_log_return) - 1) * 100), tone: 'neutral', description: `week ending ${longDate(last.week_ending)}` },
      { label: 'Weeks in the serving table', value: int(weekly.length), description: `${weekly[0].week_ending.slice(0, 4)} to ${last.week_ending.slice(0, 4)}, one row per week` },
      { label: 'Rows in the cleaned layer', value: int(sum(counts.silver)), description: `from ${int(sum(counts.bronze) + sum(counts.mongo))} raw records and documents` },
      { label: 'Quality checks logged', value: int(quality.length), description: `${critical} of them stop a load` }
    ];
    const marks = ['2021', '2026'].map(year => {
      const w = peak(weekly, year);
      const hidden = w.hh_week_high > w.hh_price * 1.05;
      return { x: ms(w.week_ending), y: w.hh_week_high, text: `${usd(w.hh_week_high)} ${hidden ? 'inside the week' : 'at the Friday close'}` };
    });
    const price = plot({
      type: 'line', x: 'time', height: 280, area: true, label: 'Henry Hub weekly close',
      series: [{ label: 'Henry Hub weekly close', color: COLORS.blue, points: weekly.map(w => [ms(w.week_ending), w.hh_price]) }],
      marks, yFormat: v => `$${v}`
    });
    const intro = contentSection({
      variant: 'plain',
      content: '<p class="ng-lede">Natural gas price swings get blamed on speculators, storage or weather. The evidence sits with different agencies and platforms, published on different days and at different frequencies.</p><p class="ng-lede">This pipeline puts trader positions, storage, weather and market odds on one weekly calendar, each number dated by when it became public, to measure what moves the Henry Hub price.</p>'
    });
    const questions = QUESTIONS.map(([id, title, text, owner]) => ({
      html: card({
        variant: 'bordered',
        content: `<div class="ng-question"><h3>${title}</h3><p>${text}</p><div class="ng-question-foot"><span class="ng-note">${owner}</span>${button({ label: 'Open', variant: 'secondary', size: 'sm', attributes: `data-goto="${id}"` })}</div></div>`
      }),
      span: 3,
      tablet: 3
    }));
    const freshness = table({
      ariaLabel: 'Loaded through, by source',
      compact: true,
      columns: [{ key: 'source', header: 'Source' }, { key: 'what', header: 'What' }, { key: 'through', header: 'Loaded through', align: 'right' }],
      rows: SOURCES.map(([source, key, what]) => ({ id: key, source, what, through: longDate(meta.through[key]) }))
    });
    return pageGrid([
      { html: intro, span: 12 },
      ...metrics.map(m => ({ html: metricCard(m), span: 3, tablet: 3 })),
      {
        html: chartSection({
          title: 'Henry Hub spot price, weekly close',
          description: 'Dollars per million Btu. Each dot is the highest daily price in its week. The February 2021 spike came and went between two Fridays, so the weekly close never shows it.',
          chart: price,
          variant: 'bordered'
        }),
        span: 8
      },
      { html: contentSection({ title: 'Loaded through', description: 'Latest date each source reaches in the serving tables', content: freshness, variant: 'bordered' }), span: 4 },
      ...questions
    ]);
  }
};
