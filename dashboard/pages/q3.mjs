import { pageGrid, chartSection, banner } from '../vendor/sesama-ui/src/index.mjs';
import { plot, COLORS } from '../lib/plots.mjs';
import { ms, usd, longDate } from '../lib/data.mjs';

function eventPanel(event) {
  const domain = [ms(event.days[0].day), ms(event.days[event.days.length - 1].day)];
  const priced = event.days.filter(d => d.hh_price != null);
  const top = priced.reduce((a, b) => (b.hh_price > a.hh_price ? b : a));
  const coldest = event.days.filter(d => d.hdd != null).reduce((a, b) => (b.hdd > a.hdd ? b : a));
  const price = plot({
    type: 'line', x: 'time', height: 200, xDomain: domain, label: `${event.title}: Henry Hub daily spot price`,
    series: [{ label: 'Henry Hub daily spot', color: COLORS.blue, points: priced.map(d => [ms(d.day), d.hh_price]) }],
    marks: [{ x: ms(top.day), y: top.hh_price, text: usd(top.hh_price) }],
    yFormat: v => `$${v}`
  });
  const weather = plot({
    type: 'line', x: 'time', height: 160, xDomain: domain, area: true, label: `${event.title}: US heating degree days`,
    series: [{ label: 'Heating degree days', color: COLORS.orange, points: event.days.map(d => [ms(d.day), d.hdd]) }],
    yFormat: v => String(v)
  });
  return chartSection({
    title: event.title,
    description: `Price peaked at ${usd(top.hh_price)} on ${longDate(top.day)}. Coldest day: ${longDate(coldest.day)}, ${coldest.hdd} heating degree days.`,
    chart: `<div class="ng-panel-pair"><h4>Henry Hub daily spot price, $ per million Btu</h4>${price}<h4>US gas-weighted heating degree days, per day</h4>${weather}</div>`,
    variant: 'bordered'
  });
}

export default {
  id: 'q3',
  label: 'Q3 Cold snaps',
  icon: 'wind',
  title: 'Q3 · What happens to the price in a cold snap?',
  render(snapshot) {
    return pageGrid([
      { html: banner({ title: 'Analysis owner: Grace', description: 'Two events, day by day. The rule for what counts as a cold snap is not agreed yet, so no count of events is shown.', tone: 'informative' }), span: 12 },
      { html: eventPanel(snapshot.q3.feb2021), span: 6 },
      { html: eventPanel(snapshot.q3.jan2026), span: 6 }
    ]);
  }
};
