import { pageGrid, metricCard, dataSection, table, badge } from '../vendor/sesama-ui/src/index.mjs';
import { int, esc } from '../lib/data.mjs';

// The log is written in Markdown; show it as plain text.
const plain = text => esc(String(text).replace(/[`*]/g, ''));
const source = section => String(section).replace(/\s*\(.*\)\s*$/, '').replace(/`/g, '');

export default {
  id: 'quality',
  label: 'Data quality',
  icon: 'shield-check',
  title: 'Data quality',
  render(snapshot) {
    const { quality } = snapshot;
    const critical = quality.filter(q => q.severity === 'critical').length;
    const recoverable = quality.filter(q => q.severity === 'recoverable').length;
    const sources = new Set(quality.map(q => q.section)).size;
    const metrics = [
      { label: 'Checks and issues logged', value: int(quality.length), description: `across ${sources} parts of the pipeline` },
      { label: 'Critical', value: int(critical), description: 'a failure stops the load and rolls it back' },
      { label: 'Recoverable', value: int(recoverable), description: 'counted, logged and handled by a stated rule' },
      { label: 'Other', value: int(quality.length - critical - recoverable), description: 'design notes and structure checks' }
    ];
    const log = table({
      ariaLabel: 'Quality log',
      attributes: 'class="ng-quality"',
      columns: [
        { key: 'id', header: 'ID', width: 84 },
        { key: 'section', header: 'Part', width: 180, render: value => esc(source(value)) },
        { key: 'severity', header: 'Severity', width: 110, render: value => badge({ label: value, tone: value === 'critical' ? 'error' : value === 'recoverable' ? 'warning' : 'neutral', size: 'sm' }) },
        { key: 'check', header: 'Check or issue', render: plain },
        { key: 'result', header: 'Result', render: plain }
      ],
      rows: quality
    });
    return pageGrid([
      ...metrics.map(m => ({ html: metricCard(m), span: 3, tablet: 3 })),
      {
        html: dataSection({ title: 'Quality log', description: 'Read from quality/quality_log.md in the repository each time the snapshot is exported', table: log, variant: 'bordered' }),
        span: 12
      }
    ]);
  }
};
