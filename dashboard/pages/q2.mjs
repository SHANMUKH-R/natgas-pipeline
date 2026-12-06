import { pageGrid, metricCard, chartSection, contentSection } from '../vendor/sesama-ui/src/index.mjs';
import { plot, COLORS } from '../lib/plots.mjs';
import { ms, int, usd, signed, longDate } from '../lib/data.mjs';

const lagLabel = k => (k === 0 ? 'same week' : `${k < 0 ? '−' : '+'}${Math.abs(k)} wk`);

export default {
  id: 'q2',
  label: 'Q2 Hedge funds',
  icon: 'trending-up',
  title: 'Q2 · Do hedge funds lead the price or follow it?',
  render(snapshot) {
    const { q2, q2_event: event } = snapshot;
    const gas = q2.lags['natural gas'];
    const wti = q2.lags['WTI crude'];
    const at = (lags, k) => lags.find(x => x.lag === k).r;
    const metrics = [
      { label: 'Same week, natural gas', value: signed(at(gas, 0)), description: 'correlation of position change with price move' },
      { label: 'Same week, WTI crude', value: signed(at(wti, 0)), description: 'the same measure for oil' },
      { label: 'One week later, natural gas', value: signed(at(gas, 1)), description: `inside the noise band of ±${q2.noise.toFixed(2)}` },
      { label: 'Weekly reports', value: int(q2.reports), description: 'CFTC reports, 2010 to 2026' }
    ];
    const bars = plot({
      type: 'bar', height: 300, label: 'Correlation of fund position change with the price move, by week offset',
      categories: gas.map(x => lagLabel(x.lag)),
      series: [
        { label: 'Natural gas (Henry Hub)', color: COLORS.blue, values: gas.map(x => x.r) },
        { label: 'WTI crude oil', color: COLORS.orange, values: wti.map(x => x.r) }
      ],
      band: { lo: -q2.noise, hi: q2.noise }, shade: [4, 4], tickEvery: 1,
      yFormat: v => signed(v), xLabel: 'When the price moved, relative to the change in fund positions (− = price first, + = funds first)'
    });
    const days = event.days.filter(d => d.hh_price != null);
    const domain = [ms(event.days[0].day), ms(event.days[event.days.length - 1].day)];
    const top = days.reduce((a, b) => (b.hh_price > a.hh_price ? b : a));
    const price = plot({
      type: 'line', x: 'time', height: 200, xDomain: domain, label: 'Henry Hub daily spot price',
      series: [{ label: 'Henry Hub daily spot', color: COLORS.blue, points: days.map(d => [ms(d.day), d.hh_price]) }],
      marks: [{ x: ms(top.day), y: top.hh_price, text: `${usd(top.hh_price)} on ${longDate(top.day)}` }],
      yFormat: v => `$${v}`
    });
    const positions = plot({
      type: 'line', x: 'time', height: 200, xDomain: domain, label: 'Managed-money net position',
      series: [{
        label: 'Fund net position', color: COLORS.orange, markers: true,
        points: event.positions.filter(p => ms(p.report_date) >= domain[0]).map(p => [ms(p.report_date), p.mm_net])
      }],
      yFormat: v => (v === 0 ? '0' : `${Math.round(v / 1000)}K`), snap: 3 * 86400000
    });
    const finding = contentSection({
      variant: 'plain',
      content: '<p class="ng-lede">Fund positions move with the price over the same days. They do not predict the next week, in gas or in crude.</p><p class="ng-note">Funds = managed money in the CFTC report. Position change is the weekly change in net position as a percent of open interest. Positions are futures and the price is spot, and a same-week correlation cannot say which side moved first.</p>'
    });
    return pageGrid([
      { html: finding, span: 12 },
      ...metrics.map(m => ({ html: metricCard(m), span: 3, tablet: 3 })),
      {
        html: chartSection({
          title: 'Funds move with the price, not ahead of it',
          description: 'Bars left of "same week" ask whether the price moved first; bars right of it ask whether funds moved first. Inside the grey band there is no detectable link.',
          chart: bars, variant: 'bordered'
        }),
        span: 7
      },
      {
        html: chartSection({
          title: 'January 2026: short into the spike',
          description: 'Funds were net short as the price took off and bought back as it rose.',
          chart: `<div class="ng-panel-pair"><h4>Henry Hub daily spot price, $ per million Btu</h4>${price}<h4>Fund net position, contracts (below zero = net short)</h4>${positions}</div>`,
          variant: 'bordered'
        }),
        span: 5
      }
    ]);
  }
};
