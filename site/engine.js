/* Senate floor engine: pure functions, no DOM.
 *
 * view(data, asOf) reports what was known about every item at the end of `asOf`
 * (YYYY-MM-DD), so the same code drives the live board and the replay.
 *
 * Ripening, Rule XXII paragraph 2: the motion is laid before the Senate "one hour
 * after the Senate meets on the following calendar day but one". In practice:
 *   filed day -> next day the Senate sits (intervening) -> the day after that it sits (ripe).
 * Every convening counts, pro formas included; days the Senate does not sit do not.
 */
var Engine = (function () {
  'use strict';

  var IDLE_DAYS = 10;   // working session days with no floor action before an item counts as idle

  var STAGE = {
    discharge: { clo: null, name: 'Discharge from committee', vote: 'discharge vote' },
    mtp:       { clo: 'Cloture on motion to proceed', name: 'Motion to proceed', vote: 'vote on the motion to proceed' },
    amdt:      { clo: 'Cloture on amendment', name: 'Amendment vote', vote: 'amendment vote' },
    final:     { clo: 'Cloture on the measure', name: 'Final passage', vote: 'final passage vote' },
    hmsg:      { clo: null, name: 'Proceed to House message', vote: 'vote to proceed to the House message' },
    concur:    { clo: 'Cloture on House amendment', name: 'Agree to House amendment', vote: 'vote on the House amendment' },
    veto:      { clo: null, name: 'Veto override', vote: 'override vote' },
    execres:   { clo: 'Cloture on en bloc resolution', name: 'Adopt en bloc resolution', vote: 'vote on the en bloc resolution' },
    nom:       { clo: 'Cloture on nomination', name: 'Confirmation', vote: 'confirmation vote' }
  };
  var LEG = ['discharge', 'mtp', 'amdt', 'final', 'hmsg', 'concur', 'veto'];

  // ---- dates (all arithmetic in UTC on plain YYYY-MM-DD strings) ----
  function add(d, n) {
    var t = new Date(d + 'T00:00:00Z'); t.setUTCDate(t.getUTCDate() + n);
    return t.toISOString().slice(0, 10);
  }
  function weekday(d) { return new Date(d + 'T00:00:00Z').getUTCDay(); }
  function plusHour(t) {
    var p = t.split(':'); return String((+p[0] + 1) % 24).padStart(2, '0') + ':' + p[1];
  }

  /** Session calendar: days that happened, days announced, then projected weekdays outside recess. */
  function calendar(data) {
    var list = data.days.map(function (x) { return { d: x.d, open: x.open, pf: x.pf, min: x.min, known: true, past: true }; });
    (data.future || []).forEach(function (x) { list.push({ d: x.d, open: x.open, pf: !!x.pf, known: true }); });
    var last = list.length ? list[list.length - 1].d : '';
    function recess(d) { return (data.recess || []).some(function (r) { return d >= r.a && d <= r.b; }); }
    return {
      list: list,
      get: function (d) { for (var i = 0; i < list.length; i++) if (list[i].d === d) return list[i]; return null; },
      /** The n-th day the Senate sits after d. */
      after: function (d, n) {
        for (var i = 0; i < list.length; i++) if (list[i].d > d && --n === 0) return list[i];
        var p = d > last ? d : last;
        for (var guard = 0; guard < 400; guard++) {
          p = add(p, 1);
          if (weekday(p) % 6 !== 0 && !recess(p) && --n === 0) return { d: p, open: null, known: false };
        }
        return null;
      },
      between: function (a, b, working) {
        return list.filter(function (x) { return x.d > a && x.d <= b && !(working && x.pf); }).length;
      }
    };
  }

  function ripen(cal, filed) {
    var mid = cal.after(filed, 1), ripe = cal.after(filed, 2);
    return { filed: filed, mid: mid && mid.d, midPf: !!(mid && mid.pf), ripe: ripe && ripe.d,
             at: ripe && ripe.open ? plusHour(ripe.open) : null,
             midKnown: !!(mid && mid.known), projected: !(mid && mid.known && ripe && ripe.known) };
  }

  /** One cloture petition as of a date. */
  function petition(cal, m, asOf, stageDone) {
    var r = ripen(cal, m.filed);
    var votes = m.votes.filter(function (v) { return v.d <= asOf; });
    var last = votes[votes.length - 1];
    var p = { stage: m.stage, amdt: m.amdt, by: m.by, votes: votes, clock: r, src: m.src, at: m.at };
    if (last) {
      p.state = last.ok ? 'invoked' : 'failed';
      p.on = last.d; p.vote = last;
      p.early = votes[0].d < r.ripe;
      p.lag = cal.between(r.ripe, votes[0].d);
    } else if (m.end && m.end.d <= asOf) {
      p.state = 'dropped'; p.on = m.end.d; p.how = m.end.how;
    } else if (stageDone && stageDone >= m.filed) {
      p.state = 'dropped'; p.on = stageDone; p.how = 'moot';
    } else {
      p.state = 'pending';
      p.phase = asOf >= r.ripe ? 'ripe' : asOf >= r.mid ? 'intervening' : 'filed';
      p.left = 1;
      while (p.phase !== 'ripe' && p.left < 9 && cal.after(asOf, p.left).d < r.ripe) p.left++;
    }
    return p;
  }

  function latest(evs, ok) {
    for (var i = evs.length - 1; i >= 0; i--) if (ok(evs[i])) return evs[i];
    return null;
  }

  /** Which stages belong on this item's route, given only what has happened so far. */
  function route(it, touched) {
    if (it.kind === 'nomination') return ['nom'];
    if (it.kind === 'enbloc') return ['execres', 'nom'];
    var second = touched.hmsg || touched.concur, first = touched.mtp || touched.amdt || touched.final || touched.discharge;
    var out = [];
    if (touched.discharge) out.push('discharge');
    if (first || !(second || touched.veto)) {
      out.push('mtp');
      if (touched.amdt) out.push('amdt');
      out.push('final');
    }
    if (touched.hmsg) out.push('hmsg');
    if (second) out.push('concur');
    if (touched.veto) out.push('veto');
    return out;
  }

  function finalWord(it, st) {
    if (st === 'nom') return 'Confirmed';
    if (st === 'veto') return 'Veto overridden';
    if (st === 'concur') return 'House amendment agreed to';
    return it.kind === 'resolution' ? 'Agreed to' : 'Passed';
  }

  function item(cal, it, asOf, live) {
    var ev = it.ev.filter(function (e) { return e.d <= asOf; });
    var mot = it.mot.filter(function (m) { return m.filed <= asOf; });
    if (!ev.length && !mot.length) return null;

    var touched = {};
    ev.forEach(function (e) { if (e.s && e.s !== 'other' && (e.s !== 'amdt')) touched[e.s] = true; });
    mot.forEach(function (m) { touched[m.stage] = true; });
    var stages = route(it, touched);

    // Outcome of each stage's own up-or-down vote.
    var out = {};
    stages.forEach(function (s) {
      // The first approval after the last setback settles a stage; later repeats don't move its date.
      var all = ev.filter(function (e) {
        return e.s === s && /^(yes|no|off|returned)$/.test(e.o) && !(s === 'amdt' && !amdtMatch(e, mot));
      });
      var bad = latest(all, function (e) { return e.o !== 'yes'; });
      out[s] = all[all.indexOf(bad) + 1] || bad;
    });
    function amdtMatch(e, ms) {
      return ms.some(function (m) { return m.stage === 'amdt' && m.amdt && (e.x || '').indexOf(m.amdt) >= 0; });
    }
    function doneFrom(s) {      // earliest date this stage, or any later one, was agreed to
      var d = null;
      for (var i = stages.indexOf(s); i < stages.length; i++) {
        var o = out[stages[i]];
        if (o && (o.o === 'yes' || (i === stages.length - 1 && o.o !== 'off')) && (!d || o.d < d)) d = o.d;
      }
      return d;
    }
    var pets = mot.map(function (m) { return petition(cal, m, asOf, doneFrom(m.stage)); });

    // Build the full route, two steps per debatable stage: cloture, then the vote itself.
    var privileged = it.kind === 'resolution' && !mot.length;
    var path = [];
    stages.forEach(function (s, i) {
      var o = out[s], ps = pets.filter(function (p) { return p.stage === s; }), p = ps[ps.length - 1];
      var laterMoved = stages.slice(i + 1).some(function (x) {
        // A petition on the bill can be filed alongside one on the substitute, so it only
        // proves the amendment was dealt with once cloture on the bill is invoked.
        return out[x] && out[x].o !== 'off' ||
          pets.some(function (q) { return q.stage === x && (s !== 'amdt' || q.state === 'invoked'); });
      });
      var c = ev.filter(function (e) { return e.s === s && (e.o === 'cyes' || e.o === 'cno'); }).pop();
      if (STAGE[s].clo && !privileged) {
        var st = { stage: s, clo: true, label: STAGE[s].clo, state: 'todo' };
        if (it.kind === 'enbloc' && s === 'nom') st.label = 'Cloture on the nominations';
        if (p) {
          st.pet = p; st.on = p.on; st.vote = p.vote;
          st.state = { invoked: 'done', failed: 'fail', dropped: 'skip', pending: 'now' }[p.state];
          st.note = { invoked: 'Invoked', failed: 'Not invoked', dropped: p.how === 'moot' ? 'Not needed' : 'Petition ' + p.how }[p.state];
          // A failed petition is not the end if the stage was later cleared some other way.
          if (p.state === 'failed' && (o && o.o === 'yes' || laterMoved)) st.state = 'skip';
        } else if (c) {
          st.state = c.o === 'cyes' ? 'done' : 'fail'; st.on = c.d; st.vote = c; st.note = c.o === 'cyes' ? 'Invoked' : 'Not invoked';
        } else if (o && o.o !== 'off' || laterMoved) { st.state = 'skip'; st.note = 'Not needed'; }
        path.push(st);
      }
      var d = { stage: s, label: STAGE[s].name, state: 'todo' };
      if (o && o.o === 'yes') { d.state = 'done'; d.on = o.d; if (o.y != null) d.vote = o; else d.note = how(o.x); }
      else if (o && o.o === 'no') { d.state = laterMoved ? 'skip' : 'fail'; d.on = o.d; if (o.y != null) d.vote = o; d.note = 'Rejected'; }
      else if (o && o.o === 'returned') { d.state = 'fail'; d.on = o.d; d.note = 'Returned to the President'; }
      else if (laterMoved) { d.state = 'skip'; d.note = 'No separate vote'; }
      else if (p && p.state === 'invoked') { d.state = 'now'; d.note = 'Up to ' + (s === 'nom' && it.kind === 'nomination' ? it.hours : 30) + ' hours of debate first'; }
      path.push(d);
    });

    // Anything already agreed to further along settles earlier loose ends.
    var pending = pets.filter(function (p) { return p.state === 'pending'; })
      .sort(function (a, b) { return a.clock.ripe < b.clock.ripe ? -1 : 1; })[0];
    var end = path[path.length - 1], fail = path.filter(function (s) { return s.state === 'fail'; }).pop();
    var now = path.filter(function (s) { return s.state === 'now' && !s.clo; })[0];
    var lastD = [].concat(ev.map(function (e) { return e.d; }), mot.map(function (m) { return m.filed; }),
      pets.map(function (p) { return p.on || ''; })).sort().pop();

    // A point of order sustained against a privileged measure strips its fast track and ends it.
    var fell = latest(ev, function (e) { return e.s === 'other' && e.o === 'yes' && /^(is the )?point of order well taken/i.test(e.x || ''); });
    var S;
    if (end.state === 'done') S = { code: 'passed', text: finalWord(it, end.stage), on: end.on, vote: end.vote, note: end.note };
    else if (pending) {
      var c = pending.clock, lab = STAGE[pending.stage].clo.replace(/^Cloture/, 'cloture');
      S = { code: 'await', text: 'Awaiting ' + (pending.stage === 'nom' || pending.stage === 'final' ? 'cloture vote' : 'vote: ' + lab),
            pet: pending, on: c.filed };
    }
    else if (fail) {
      S = { code: 'failed', on: fail.on, vote: fail.vote,
            text: fail.clo ? fail.label + ' failed' : fail.note === 'Returned to the President' ? fail.note :
              end === fail ? (fail.stage === 'nom' ? 'Nomination rejected' : fail.stage === 'veto' ? 'Veto sustained' : 'Rejected')
                : fail.label + ' rejected' };
    }
    else if (fell) S = { code: 'failed', text: 'Fell on a point of order', on: fell.d, vote: fell };
    else if (now) S = { code: 'post', text: 'Cloture invoked, ' + STAGE[now.stage].vote + ' next', stage: now.stage,
                        on: (path[path.indexOf(now) - 1] || {}).on, vote: (path[path.indexOf(now) - 1] || {}).vote };
    else {
      var prog = path.filter(function (s) { return s.state === 'done'; }).pop();
      var gone = pets.filter(function (p) { return p.state === 'dropped' && p.how !== 'moot'; }).pop();
      if (prog) S = { code: 'open', text: prog.label + (prog.clo ? ': cloture invoked' : ' agreed to') + ', pending', on: prog.on, vote: prog.vote };
      else if (gone) S = { code: 'open', text: 'Cloture petition ' + gone.how, on: gone.on };
      else {
        var mtp = latest(ev, function (e) { return e.s === 'mtp'; });
        S = { code: 'open', on: lastD, text: !mtp ? 'Considered on the floor' :
          mtp.o === 'off' ? 'Motion to proceed withdrawn' : 'Motion to proceed made, no vote yet' };
      }
    }

    var settled = S.code === 'passed' || (S.code === 'failed' && fail === end);
    if (!settled) {
      var next = cal.after(asOf, 1), sch = (it.sch || []).filter(function (x) {
        return (next && x['for'] === next.d) || (live && x['for'] === asOf && lastVote(it, asOf, x.what));
      });
      if (sch.length) S.sched = sch;
    }
    function lastVote(i, d, what) {   // still outstanding today?
      return what === 'cloture' ? !i.mot.some(function (m) { return m.votes.some(function (v) { return v.d === d; }); })
        : !i.ev.some(function (e) { return e.d === d && e.y != null; });
    }
    // Not yet in senate.gov's records: the event behind this status came from the Press Gallery log.
    S.press = ev.some(function (e) { return e.src && e.d === S.on; }) || mot.some(function (m) {
      return m.src && m.filed === S.on || m.votes.some(function (v) { return v.src && v.d === S.on; }); });
    if (live && live.id === it.id) S.voting = live;
    var idle = cal.between(lastD, asOf, true);

    var tags = {};
    tags[it.kind] = 1;
    if (mot.length) tags.filed = 1; else tags.nocloture = 1;
    if (S.code === 'await') tags['await'] = 1;
    if (pets.some(function (p) { return p.state === 'invoked'; })) tags.invoked = 1;
    if (pets.some(function (p) { return p.state === 'dropped' && p.how !== 'moot'; })) tags.withdrawn = 1;
    if (S.code === 'passed') tags.passed = 1;
    if (S.code === 'failed') tags.failed = 1;
    if (S.sched) tags.sched = 1;
    if (!settled && idle >= IDLE_DAYS) tags.idle = 1;

    return { it: it, status: S, path: path, pets: pets, ev: ev, tags: tags, last: lastD, idle: idle, settled: settled,
             pending: pending || null };
  }

  function how(x) {
    return /voice vote/i.test(x || '') ? 'Voice vote' : /unanimous consent/i.test(x || '') ? 'Unanimous consent' : 'No roll call';
  }

  function view(data, asOf, live) {
    var cal = calendar(data);
    live = live && (data.voting || true);
    return { cal: cal, asOf: asOf, items: data.items.map(function (i) { return item(cal, i, asOf, live); }).filter(Boolean) };
  }

  return { view: view, calendar: calendar, ripen: ripen, add: add, STAGE: STAGE, IDLE_DAYS: IDLE_DAYS };
})();
if (typeof module !== 'undefined') module.exports = Engine;
