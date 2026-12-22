// The one place the site gets its data. Today: the snapshot written by export_snapshot.py.
// A live source (an API in front of gold) only has to return the same shape from here.

import { runeIcon } from '../vendor/sesama-ui/src/icons/rune-icons.mjs';

let pending;

export function loadSnapshot() {
  pending ??= fetch('snapshot/snapshot.json', { cache: 'no-store' }).then(response => {
    if (!response.ok) throw new Error(`snapshot not found (${response.status}). Run: uv run python dashboard/export_snapshot.py`);
    return response.json();
  });
  return pending;
}

export const icon = (name, size = 16) => runeIcon(name, size);

export const ms = iso => Date.parse(`${iso}T00:00:00Z`);

export const longDate = iso => new Date(ms(iso)).toLocaleDateString('en-US', {
  year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC'
});

export const int = value => Math.round(value).toLocaleString('en-US');

export const usd = value => `$${Number(value).toFixed(2)}`;

export const signed = (value, digits = 2) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(digits)}`;

export const percent = (value, digits = 1) => `${signed(value, digits)}%`;

export const esc = value => String(value ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
