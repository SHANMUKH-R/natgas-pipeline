import { pageGrid, contentSection, listRow, avatar } from '../vendor/sesama-ui/src/index.mjs';

const PEOPLE = [
  { name: 'Rohan Suri', role: 'Project manager', metadata: 'Kalshi, Polymarket, MongoDB · Q4' },
  { name: 'Shanmukh Rachakunta', role: 'Architecture and integration', metadata: 'CFTC, database, serving table · Q2' },
  { name: 'Sravana Ravella', role: 'Weather and calendar', metadata: 'NOAA, shared weekly calendar' },
  { name: 'Grace Umba', role: 'Energy data', metadata: 'EIA · Q1 and Q3' }
];
const COURSE = [
  ['Course', '95-815 Data Engineering, Carnegie Mellon University'],
  ['Term', 'Fall 2026, Mini 2'],
  ['Mentor', 'Yara Yao']
];
const STACK = [
  ['Raw and cleaned tables', 'PostgreSQL on Supabase, schemas bronze, silver, gold'],
  ['Raw JSON', 'MongoDB Atlas'],
  ['Jobs', 'Python for fetching, SQL for cleaning and the serving tables'],
  ['Checks', 'Quality checks in every job, lint and unit tests on every pull request'],
  ['This site', 'Plain HTML, CSS and JavaScript on the Sesama UI design system']
];

const person = p => `<li>${listRow({ variant: 'plain', title: p.name, description: p.role, leading: avatar({ name: p.name, size: 28 }), trailing: `<span class="sx-help">${p.metadata}</span>` })}</li>`;
const facts = rows => `<dl class="ng-facts">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`;

export default {
  id: 'team',
  label: 'Team',
  icon: 'users',
  title: 'Team',
  render() {
    return pageGrid([
      { html: contentSection({ title: 'Team 5', description: 'Section B2', content: `<ul class="ng-people">${PEOPLE.map(person).join('')}</ul>`, variant: 'bordered' }), span: 6 },
      {
        html: `<div class="ng-stack">${contentSection({ title: 'Course', content: facts(COURSE), variant: 'bordered' })}${contentSection({ title: 'Built with', content: facts(STACK), variant: 'bordered' })}</div>`,
        span: 6
      }
    ]);
  }
};
