// Shell, navigation and the walkthrough order. Each page is a module in pages/ that returns
// Sesama markup for the main panel; this file owns the sidebar, the header and the keys.

import {
  appShell, initAppShell, workspaceSidebar, pageHeader, pageLayout, badge, banner, iconButton, mount
} from './vendor/sesama-ui/src/index.mjs';
import { loadSnapshot, icon, longDate, esc } from './lib/data.mjs';
import { mountPlots } from './lib/plots.mjs';
import overview from './pages/overview.mjs';
import architecture from './pages/architecture.mjs';
import quality from './pages/quality.mjs';
import q1 from './pages/q1.mjs';
import q2 from './pages/q2.mjs';
import q3 from './pages/q3.mjs';
import q4 from './pages/q4.mjs';
import team from './pages/team.mjs';

// The order here is the order of the talk: arrow keys and the header pager follow it.
const SECTIONS = [
  { title: null, pages: [overview] },
  { title: 'Pipeline', pages: [architecture, quality] },
  { title: 'Questions', pages: [q1, q2, q3, q4] },
  { title: 'Project', pages: [team] }
];
const PAGES = SECTIONS.flatMap(section => section.pages);
const app = document.getElementById('app');
let current = null;

const pageFromHash = () => PAGES.find(page => `#/${page.id}` === location.hash) || PAGES[0];
const treeItem = (page, active) => ({ id: page.id, label: page.label, icon: icon(page.icon), active: page === active });

function sidebar(active) {
  return workspaceSidebar({
    brand: { name: 'Natural gas pipeline', badge: 'Team 5' },
    workspaceSelector: '<span hidden></span>',
    headerAction: `<button type="button" class="ibtn" data-shell-toggle aria-expanded="true" aria-label="Hide sidebar">${icon('panel-left')}</button>`,
    navigation: SECTIONS[0].pages.map(page => treeItem(page, active)),
    groups: SECTIONS.slice(1).map(section => ({
      title: section.title,
      items: section.pages.map(page => treeItem(page, active))
    })),
    projects: '',
    projectsTitle: '',
    profile: `<footer class="sb-profile"><span class="sb-profile-info ng-course"><span class="sb-profile-name">95-815 Data Engineering</span><span class="sb-profile-role">Carnegie Mellon · Fall 2026</span></span><button type="button" class="ibtn" data-shell-theme aria-label="Toggle theme">${icon('sun')}</button></footer>`
  });
}

function header(page, snapshot) {
  const index = PAGES.indexOf(page);
  const through = snapshot ? badge({ label: `Data through ${longDate(snapshot.meta.through.weekly_natgas)}`, tone: 'neutral' }) : '';
  const pager = `<div class="ng-pager">${iconButton({ icon: 'chevron-left', ariaLabel: 'Previous section', disabled: index === 0, attributes: 'data-goto="prev"' })}<span class="ng-pager-count">${index + 1} / ${PAGES.length}</span>${iconButton({ icon: 'chevron-right', ariaLabel: 'Next section', disabled: index === PAGES.length - 1, attributes: 'data-goto="next"' })}</div>`;
  return pageHeader({ title: page.title, icon: icon(page.icon), actions: through + pager });
}

function paint(markup) {
  const shell = app.querySelector('[data-sui-app-shell]');
  if (!shell) {
    app.innerHTML = markup;
    initAppShell(app.querySelector('[data-sui-app-shell]'));
    mount(app.querySelector('[data-sui-workspace-sidebar]'));
    return;
  }
  const template = document.createElement('template');
  template.innerHTML = markup;
  shell.querySelector('.sb-main').replaceWith(template.content.querySelector('.sb-main'));
}

async function show(page) {
  current?.dispose();
  let snapshot = null;
  let content;
  try {
    snapshot = await loadSnapshot();
    content = page.render(snapshot);
  } catch (error) {
    content = banner({ title: 'This page could not be drawn', description: esc(error.message), tone: 'error' });
  }
  paint(appShell({ sidebar: sidebar(page), header: header(page, snapshot), content: pageLayout(content, { variant: 'data' }) }));
  const main = app.querySelector('.sb-main');
  const session = mount(main);
  const stopPlots = mountPlots(main);
  const stopPage = snapshot && page.mounted ? page.mounted(main, snapshot) : null;
  current = { page, dispose() { stopPage?.(); stopPlots(); session.destroy(); } };
  for (const item of app.querySelectorAll('[data-sui-workspace-sidebar] [data-sel]')) {
    const active = item.dataset.treeKey === page.id;
    item.classList.toggle('on', active);
    item.toggleAttribute('data-active', active);
    if (active) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  }
  document.title = `${page.label} · What really moves natural gas prices?`;
  main.querySelector('.sb-content, .sx-page-layout')?.scrollTo?.(0, 0);
}

function go(target) {
  const here = pageFromHash();
  const index = PAGES.indexOf(here);
  const page = target === 'next' ? PAGES[index + 1] : target === 'prev' ? PAGES[index - 1] : PAGES.find(p => p.id === target);
  if (page && page !== here) location.hash = `#/${page.id}`;
}

document.addEventListener('click', event => {
  const link = event.target.closest('[data-goto]');
  if (link) { event.preventDefault(); go(link.dataset.goto); return; }
  const item = event.target.closest('[data-sui-workspace-sidebar] [data-tree-key]');
  if (item && PAGES.some(page => page.id === item.dataset.treeKey)) {
    event.preventDefault();
    event.stopImmediatePropagation();
    go(item.dataset.treeKey);
  }
}, true);

// Arrow keys and Page Up / Page Down (what a presenter clicker sends) step through the talk.
document.addEventListener('keydown', event => {
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.target.closest?.('input, textarea, select, [contenteditable], dialog')) return;
  const paging = event.key === 'PageDown' || event.key === 'PageUp';
  const arrows = event.key === 'ArrowRight' || event.key === 'ArrowLeft';
  if (!paging && !arrows) return;
  // tabs, the canvas and tables use the arrow keys themselves; Page Up / Down always step
  if (arrows && (event.defaultPrevented || event.target.closest?.('[role="tablist"], [data-sui-canvas], [data-sui-table], .sc-chart'))) return;
  event.preventDefault();
  go(event.key === 'PageDown' || event.key === 'ArrowRight' ? 'next' : 'prev');
}, true);

window.addEventListener('hashchange', () => show(pageFromHash()));
show(pageFromHash());
