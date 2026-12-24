/* Run: tests/run.sh  (uses macOS's built-in JavaScriptCore; also works under node) */
if (typeof load === 'function') { load('site/engine.js'); var D = JSON.parse(read('site/data.json')); }
else { var fs = require('fs'); var Engine = require('../site/engine.js'); var D = JSON.parse(fs.readFileSync('site/data.json')); var print = console.log; }
var fails = 0, n = 0;
function eq(got, want, name) {
  n++; if (JSON.stringify(got) !== JSON.stringify(want)) { fails++; print('FAIL ' + name + '\n   got  ' + JSON.stringify(got) + '\n   want ' + JSON.stringify(want)); }
}
// --- ripening on a small fixed calendar: Thu, Fri pro forma, (weekend), Mon, Tue ---
var F = { days: [{ d: '2026-03-05', open: '10:00', min: 300 }, { d: '2026-03-06', open: '09:00', min: 1, pf: true },
  { d: '2026-03-09', open: '15:00', min: 300 }, { d: '2026-03-10', open: '10:00', min: 300 }],
  future: [{ d: '2026-03-11', open: '10:00' }], recess: [{ a: '2026-03-16', b: '2026-03-20' }], items: [] };
var c = Engine.calendar(F);
function r(d) { var x = Engine.ripen(c, d); return [x.mid, x.ripe, x.at, x.projected]; }
eq(r('2026-03-05'), ['2026-03-06', '2026-03-09', '16:00', false], 'pro forma counts as the intervening day; ripe 1h after convening');
eq(r('2026-03-09'), ['2026-03-10', '2026-03-11', '11:00', false], 'plain Monday filing ripens Wednesday');
eq(r('2026-03-10'), ['2026-03-11', '2026-03-12', null, true], 'unannounced day is projected');
eq(r('2026-03-13'), ['2026-03-23', '2026-03-24', null, true], 'projection skips weekends and recess');

F.items = [{ id: 'S-2', kind: 'bill', num: 'S. 2', name: 'T', hours: 30, mot: [{ stage: 'mtp', filed: '2026-03-10', votes: [] }], ev: [] }];
eq(Engine.view(F, '2026-03-10').items[0].status.pet.left, 2, 'countdown includes a projected ripening day');
eq(Engine.view(F, '2026-03-11').items[0].status.pet.left, 1, '... and drops to one');

// --- lifecycle of one bill, checked day by day ---
F.items = [{ id: 'S-1', kind: 'bill', num: 'S. 1', name: 'Test', hours: 30,
  mot: [{ stage: 'mtp', filed: '2026-03-05', by: 'X', votes: [{ d: '2026-03-09', y: 61, n: 39, num: 1, ok: true }] }],
  ev: [{ d: '2026-03-10', s: 'mtp', o: 'yes', num: 2, y: 60, n: 40 }, { d: '2026-03-11', s: 'final', o: 'yes', x: 'by Voice Vote' }] }];
function at(d) { var v = Engine.view(F, d).items[0]; return v ? [v.status.code, v.path.map(function (p) { return p.state; }).join()] : null; }
eq(at('2026-03-04'), null, 'absent before anything happens');
eq(at('2026-03-05'), ['await', 'now,todo,todo,todo'], 'petition filed');
eq(at('2026-03-09'), ['post', 'done,now,todo,todo'], 'cloture invoked');
eq(at('2026-03-10'), ['open', 'done,done,todo,todo'], 'proceeding to the bill');
eq(at('2026-03-11'), ['passed', 'done,done,skip,done'], 'passed without a second cloture');

// --- real records from the 2nd session, 119th Congress (skipped once the data moves on) ---
if (D.congress === 119 && D.session === 2) {
  var R = Engine.calendar(D), on = function (id, d) { return Engine.view(D, d).items.filter(function (x) { return x.it.id === id; })[0]; };
  eq(Engine.ripen(R, '2026-12-17').ripe, '2026-12-19', 'Dec 17 petitions ripen Saturday Dec 19');
  eq(Engine.ripen(R, '2026-09-17').ripe, '2026-09-22', 'Sep 18 pro forma counts');
  eq(on('S-4784', '2026-12-24').status.code, 'failed', 'NDAA stalled');
  eq(on('S-4784', '2026-12-24').pets[0].votes.length, 2, 'NDAA cloture vote reconsidered');
  eq(on('S-4668', '2026-09-28').status.text, 'Passed', 'S. 4668 passes the Senate in September');
  eq(on('S-4668', '2026-12-17').status.code, 'await', '... and is back on the House amendment in December');
  eq(on('HR-6500', '2026-08-08').pets.map(function (p) { return p.state; }), ['invoked', 'invoked', 'dropped'], 'moot petition');
  eq(on('PN1022-24', '2026-12-24').status.text, 'Nomination rejected', 'rejected nominee');
  eq(on('ENBLOC-979', '2026-12-24').status.text, 'Confirmed', 'en bloc package');
  eq(on('SJRES-98', '2026-12-24').status.text, 'Fell on a point of order', 'war powers resolution loses privilege');
  var codes = {}, days = D.days.map(function (x) { return x.d; });
  days.forEach(function (d) {
    Engine.view(D, d).items.forEach(function (x) {
      codes[x.status.code] = 1;
      var open = x.pets.some(function (p) { return p.state === 'pending'; });
      if ((x.status.code === 'await') !== (open && x.path[x.path.length - 1].state !== 'done')) eq(d + x.it.id, '', 'await iff a petition is pending');
      if (x.status.code === 'passed' && x.path.some(function (p) { return p.state === 'now'; })) eq(d + x.it.id, '', 'finished item has no live step');
    });
  });
  // Rule XXII backtest: no vote may come before the computed day unless consent allowed it.
  var t = { early: 0, same: 0, later: 0 };
  D.items.forEach(function (i) { i.mot.forEach(function (m) {
    if (!m.votes.length || m.votes[0].uc) return;
    var k = Engine.ripen(R, m.filed).ripe, v = m.votes[0].d; t[v < k ? 'early' : v > k ? 'later' : 'same']++; }); });
  print('backtest of 2026 cloture votes vs computed ripening day: ' + JSON.stringify(t));
}
print(fails ? fails + ' of ' + n + ' checks failed' : 'all ' + n + ' checks passed');
if (fails) { if (typeof quit === 'function') quit(1); else process.exit(1); }
