// Run by tests/run.sh with JavaScriptCore's module mode.
import { due } from '../clock/index.js';
const t = Date.parse('2027-01-05T16:00:00Z'), ago = m => new Date(t - m * 60000).toISOString();
const st = (m, o = {}) => ({ generated: ago(m), newest: 'B', open: false, sits: ['2027-01-05'], ...o });
const cases = [[due(null, 'B', t), 'no published status'], [due(st(1), 'C', t), ''], [due(st(3), 'C', t), 'new Press Gallery entry'],
  [due(st(3), 'B', t), ''], [due(st(3), null, t), ''], [due(st(11), 'B', t), 'routine refresh'], [due(st(60, { sits: [] }), 'B', t), ''],
  [due(st(60, { sits: [], open: true }), 'B', t), 'routine refresh'], [due(st(121, { sits: [] }), 'B', t), 'routine refresh']];
const bad = cases.filter(([a, b]) => a !== b);
(globalThis.print || console.log)(bad.length ? 'FAIL clock ' + JSON.stringify(bad) : `all ${cases.length} clock checks passed`);
