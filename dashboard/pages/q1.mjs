import { pageGrid, metricCard, chartSection, banner } from '../vendor/sesama-ui/src/index.mjs';
import { plot, COLORS } from '../lib/plots.mjs';
import { int, longDate, signed } from '../lib/data.mjs';

const SEASONS = [['withdrawal', 'Withdrawal season (Nov to Mar)', COLORS.blue], ['injection', 'Injection season (Apr to Oct)', COLORS.orange]];

export default {
  id: 'q1',
  label: 'Q1 Storage and weather',
  icon: 'cloud-snow',
  title: 'Q1 · Do storage surprises and weather move the price?',
  render(snapshot) {
    const weeks = snapshot.weekly.filter(w => w.storage_new_report && w.storage_surprise_bcf != null
      && w.storage_week_hdd_anomaly != null && w.hh_log_return != null);
    const bySeason = build => SEASONS.map(([key, label, color]) => ({
      label, color, points: weeks.filter(w => w.gas_season === key).map(build)
    }));
    const tip = w => `Week ending ${longDate(w.week_ending)}`;
    const draw = weeks.reduce((a, b) => (b.storage_surprise_bcf < a.storage_surprise_bcf ? b : a));
    const build = weeks.reduce((a, b) => (b.storage_surprise_bcf > a.storage_surprise_bcf ? b : a));
    const metrics = [
      { label: 'Weeks with a new storage report', value: int(weeks.length), description: `${longDate(weeks[0].week_ending)} to ${longDate(weeks[weeks.length - 1].week_ending)}` },
      { label: 'Largest draw against normal', value: `${signed(draw.storage_surprise_bcf, 0)} Bcf`, description: `report public in the week ending ${longDate(draw.week_ending)}` },
      { label: 'Largest build against normal', value: `${signed(build.storage_surprise_bcf, 0)} Bcf`, description: `report public in the week ending ${longDate(build.week_ending)}` }
    ];
    const price = plot({
      type: 'scatter', height: 320, label: 'Storage surprise against price change',
      series: bySeason(w => [w.storage_surprise_bcf, w.hh_log_return * 100, tip(w)]),
      xLabel: 'Storage surprise (Bcf)', yLabel: 'Price change (log %)',
      xFormat: v => signed(v, 0), yFormat: v => signed(v, 0)
    });
    const weather = plot({
      type: 'scatter', height: 320, label: 'Weather against storage surprise',
      series: bySeason(w => [w.storage_week_hdd_anomaly, w.storage_surprise_bcf, tip(w)]),
      xLabel: 'Heating degree days against normal, storage week', yLabel: 'Storage surprise (Bcf)',
      xFormat: v => signed(v, 0), yFormat: v => signed(v, 0)
    });
    return pageGrid([
      { html: banner({ title: 'Analysis owner: Grace', description: 'These panels show the serving data for this question. The measured effect goes here when her analysis is in.', tone: 'informative' }), span: 12 },
      ...metrics.map(m => ({ html: metricCard(m), span: 4, tablet: 3 })),
      {
        html: chartSection({
          title: 'Storage surprise and the price that week',
          description: 'Each dot is one week. Surprise = that week\'s storage change minus the average change for the same week in the five previous years. Price change is the Henry Hub log return times 100.',
          chart: price, variant: 'bordered'
        }),
        span: 6
      },
      {
        html: chartSection({
          title: 'How much of the surprise is weather',
          description: 'The same weeks. A colder week than normal (to the right) means more gas burned, so a bigger draw than normal (lower).',
          chart: weather, variant: 'bordered'
        }),
        span: 6
      }
    ]);
  }
};
