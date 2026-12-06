import { pageGrid, chartSection, contentSection, banner, tabs, table } from '../vendor/sesama-ui/src/index.mjs';
import { plot, COLORS } from '../lib/plots.mjs';
import { ms, int, usd, longDate } from '../lib/data.mjs';

const monthName = iso => new Date(ms(iso)).toLocaleDateString('en-US', { month: 'short', timeZone: 'UTC' });

function eventPlot(rows) {
  const settled = rows[0].settlement_value;
  const close = rows[0].close_date;
  return plot({
    type: 'line', x: 'time', height: 280, zero: false, label: `Implied month-end price and futures, event closing ${longDate(close)}`,
    series: [
      { label: 'Price implied by Kalshi odds', color: COLORS.blue, points: rows.map(r => [ms(r.price_date), r.implied_median]) },
      { label: 'Front-month futures close', color: COLORS.orange, points: rows.map(r => [ms(r.price_date), r.futures_close]) }
    ],
    marks: settled == null ? [] : [{ x: ms(close), y: settled, text: `settled ${usd(settled)}`, color: 'var(--text-default)', above: true }],
    yFormat: v => `$${v.toFixed(2)}`
  });
}

export default {
  id: 'q4',
  label: 'Q4 Prediction markets',
  icon: 'chart-pie',
  title: 'Q4 · Do prediction markets see price moves coming?',
  render(snapshot) {
    const { q4 } = snapshot;
    const events = new Map();
    for (const row of q4.implied) {
      if (!events.has(row.event_id)) events.set(row.event_id, []);
      events.get(row.event_id).push(row);
    }
    const list = [...events.values()];
    const eventTabs = tabs({
      variant: 'segmented', ariaLabel: 'Kalshi monthly event', activeTabId: list[list.length - 2]?.[0].event_id,
      tabs: list.map(rows => ({ id: rows[0].event_id, label: monthName(rows[0].close_date), content: eventPlot(rows) }))
    });
    const horizons = [...new Set(q4.forecast_rows.map(r => r.horizon_days))];
    const counts = table({
      ariaLabel: 'Forecasts by platform and horizon',
      compact: true,
      fixed: true,
      minWidth: 0,
      columns: [{ key: 'platform', header: 'Platform' }, ...horizons.map(h => ({ key: `h${h}`, header: `${h} day${h > 1 ? 's' : ''}`, align: 'right' }))],
      rows: [...new Set(q4.forecast_rows.map(r => r.platform))].map(platform => ({
        id: platform,
        platform: platform[0].toUpperCase() + platform.slice(1),
        ...Object.fromEntries(horizons.map(h => [`h${h}`, int(q4.forecast_rows.find(r => r.platform === platform && r.horizon_days === h)?.n ?? 0)]))
      }))
    });
    const held = q4.corrected_build
      ? banner({ title: 'Accuracy scores are not on this page yet', description: 'The serving tables now hold the corrected build. Which scores to show here is still to be agreed.', tone: 'neutral' })
      : banner({
        title: 'Accuracy scores are held back',
        description: 'The serving tables shown here were built before the fixes for empty order books and early-closing markets. Scores appear once the corrected build is loaded.',
        tone: 'warning'
      });
    return pageGrid([
      { html: banner({ title: 'Analysis owner: Rohan', description: 'A Kalshi monthly event is a ladder of "will gas close above $X" markets. The strike where the odds cross 50% is the price the market implies for month end.', tone: 'informative' }), span: 12 },
      { html: held, span: 12 },
      {
        html: chartSection({
          title: 'Price implied by the odds, next to futures',
          description: 'One Kalshi monthly event at a time. For most of the month the futures line is the expiring contract, not the one the event settles on, so compare levels only in the last days.',
          chart: eventTabs, variant: 'bordered'
        }),
        span: 8
      },
      {
        html: contentSection({
          title: 'Forecasts available to score',
          description: 'Resolved markets that had a price this many days before they closed',
          content: counts, variant: 'bordered'
        }),
        span: 4
      }
    ]);
  }
};
