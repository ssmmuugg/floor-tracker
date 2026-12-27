{
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
  const web = u => /^https:\/\//.test(u || '') ? esc(u) : '#';
  const MON = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
  const DOW = 'Sun Mon Tue Wed Thu Fri Sat'.split(' ');
  const KINDS = { bill: ['Bill', 'Bills'], nomination: ['Nomination', 'Nominations'], enbloc: ['En bloc nominations', 'En bloc packages'], resolution: ['Resolution', 'Resolutions'] };
  const TAGS = [['await', 'Awaiting cloture vote'], ['sched', 'Vote scheduled'], ['filed', 'Cloture filed'], ['invoked', 'Cloture invoked'],
    ['passed', 'Passed or confirmed'], ['failed', 'Failed'], ['withdrawn', 'Petition withdrawn'], ['nocloture', 'No cloture filed'], ['idle', 'No recent activity']];
  const CMTE = { AF: ['Agriculture', 'Agriculture, Nutrition, and Forestry'], AP: ['Appropriations', 'Appropriations'], AS: ['Armed Services', 'Armed Services'],
    BK: ['Banking', 'Banking, Housing, and Urban Affairs'], BU: ['Budget', 'the Budget'], CM: ['Commerce', 'Commerce, Science, and Transportation'],
    EG: ['Energy', 'Energy and Natural Resources'], EV: ['Environment', 'Environment and Public Works'], FI: ['Finance', 'Finance'], FR: ['Foreign Relations', 'Foreign Relations'],
    HR: ['HELP', 'Health, Education, Labor, and Pensions'], GA: ['Homeland Security', 'Homeland Security and Governmental Affairs'], IA: ['Indian Affairs', 'Indian Affairs'],
    IN: ['Intelligence', 'Intelligence'], JU: ['Judiciary', 'the Judiciary'], RA: ['Rules', 'Rules and Administration'], SB: ['Small Business', 'Small Business and Entrepreneurship'], VA: ["Veterans' Affairs", "Veterans' Affairs"] };
  const HOW = { agency: 'Matched by agency; senate.gov drops the referral after confirmation.', subject: 'Matched by subject. The bill was not referred in the Senate, or its text was replaced.',
    house: 'Not referred in the Senate. Matched from the House committee.' };
  const cmtes = it => (it.cmte || []).filter(c => CMTE[c]);
  const GROUPS = [
    ['await', 'Awaiting a cloture vote', 'A petition is filed and the clock is running.'],
    ['post', 'Cloture invoked, final vote ahead', 'Debate is capped. The next vote is on the question itself.'],
    ['open', 'On the floor, no petition pending', 'Taken up or moved, but not resolved.'],
    ['failed', 'Stopped by a vote', 'Cloture, a motion or the final question failed. Some can be brought back.'],
    ['passed', 'Passed or confirmed', '']];

  let current, picked = '', data, asOf, today, open = new Set();
  const on = { kind: new Set(), tag: new Set(), cmte: new Set() };

  const day = d => { const [y, m, n] = d.split('-').map(Number); return { y, m: MON[m - 1], n, w: DOW[new Date(Date.UTC(y, m - 1, n)).getUTCDay()] }; };
  const short = d => { const x = day(d); return `${x.m} ${x.n}`; };
  const wday = d => { const x = day(d); return `${x.w}, ${x.m} ${x.n}`; };
  const clock = t => { if (!t) return ''; let [h, m] = t.split(':').map(Number); const p = h < 12 ? 'a.m.' : 'p.m.'; h = h % 12 || 12; return `${h}${m ? ':' + String(m).padStart(2, '0') : ''} ${p}`; };
  const stop = s => s.endsWith('.') ? s : s + '.';
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const eastern = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
  const tally = v => v && v.y != null ? `${v.y}–${v.n}` : '';
  const voteUrl = n => `https://www.senate.gov/legislative/LIS/roll_call_votes/vote${data.congress}${data.session}/vote_${data.congress}_${data.session}_${String(n).padStart(5, '0')}.htm`;
  const voteLink = v => v && v.num ? `<a href="${web(voteUrl(v.num))}">${tally(v)}, vote ${v.num}</a>` : tally(v);
  const initials = n => { const p = n.replace(/,? (Jr\.?|Sr\.?|I{2,3}|IV)$/, '').split(/\s+/); return (p[0][0] + p[p.length - 1][0]).toUpperCase(); };

  function clockHTML(p) {
    const c = p.clock, est = ['', c.midKnown ? '' : ' (projected)', c.projected ? ' (projected)' : ''];
    const steps = [[c.filed, 'Filed', [p.at && clock(p.at), p.by && `by ${esc(p.by)}`].filter(Boolean).join(' ')], [c.mid, 'Intervening day', c.midPf ? 'pro forma session' : ''],
      [c.ripe, 'Ripens', c.at ? `${clock(c.at)}` : '1 hour after convening']];
    return `<span class="clock">${steps.map(([d, l, x], i) => `<span class="${asOf >= d ? 'hit' : 'wait'}${i === 2 ? ' last' : ''}">${l}<b>${wday(d)}${est[i]}</b>${x}</span>`).join('')}</span>`;
  }

  function statusHTML(x) {
    const s = x.status; let d = '';
    if (s.code === 'await') {
      const p = s.pet;
      d = p.phase === 'ripe' ? `ripe since ${wday(p.clock.ripe)}, vote can come any time`
        : p.left === 1 ? 'ripens the next day the Senate sits' : `ripens in ${plural(p.left, 'session day')}`;
    } else d = [tally(s.vote) || (s.note && s.note !== 'Rejected' ? s.note : ''), s.on ? wday(s.on) : ''].filter(Boolean).join(', ');
    const n = s.sched && s.sched[0], w = s.voting;
    return `<span class="stat"><strong>${esc(s.text)}</strong><span class="d">${esc(d)}</span></span>` +
      (s.press ? '<span class="live">Live from the Press Gallery, not yet in Senate records</span>' : '') +
      (w ? `<span class="sched voting">Voting now: ${esc(w.clo ? 'motion to invoke cloture' : Engine.STAGE[w.s].vote)}, began ${clock(w.at)}</span>` : n ? `<span class="sched">Vote scheduled ${wday(n.for)}${n.at ? ' at about ' + esc(n.at) : ''}: ${n.what === 'cloture' ? 'motion to invoke cloture' : esc((x.path.find(p => !p.clo && /now|todo/.test(p.state)) || { label: 'vote' }).label.toLowerCase())}</span>` : '');
  }

  const MARK = { done: '✓', fail: '×', now: '•', skip: '', todo: '' }, SAY = { done: 'Done', fail: 'Failed', now: 'Current step', skip: 'Skipped', todo: 'Not reached' };

  function cardHTML(x) {
    const i = x.it, o = open.has(i.id);
    return `<article class="card ${i.kind} ${x.status.code}${o ? ' exp' : ''}">
      <div class="side">${i.kind === 'nomination' ? `<span class="face" aria-hidden="true">${esc(initials(i.name))}</span>` : ''}<span>${KINDS[i.kind][0]}</span><b>${esc(i.num)}</b></div>
      <button class="head" type="button" data-open="${esc(i.id)}" aria-expanded="${o}">
        <span class="line"><span><span class="name">${esc(i.name)}</span>${descHTML(i)}${cmteHTML(i)}</span><span class="more">${o ? 'Close' : 'Full path'}</span></span>
        ${statusHTML(x)}
        <span class="mini" role="img" aria-label="${esc(x.path.map(p => p.label + ': ' + SAY[p.state]).join('; '))}">${x.path.map(p => `<i class="${p.state}"></i>`).join('')}</span>
        ${x.status.code === 'await' ? clockHTML(x.status.pet) : ''}
      </button>${o ? bodyHTML(x) : ''}</article>`;
  }

  function cmteHTML(i) {
    const c = cmtes(i);
    return c.length ? `<span class="cmte">${c.length > 3 ? `${c.length} committees` : c.map(k => CMTE[k][0]).join(', ')}</span>` : '';
  }

  function descHTML(i) {
    const t = i.kind === 'enbloc' ? `Considered together under S.Res. ${i.id.slice(7)}` : i.kind === 'nomination' ? i.desc.replace(/^.*?, (?=(of|to be) )/, '') : i.desc;
    const veh = i.vehicle ? 'Legislative vehicle. Original title: ' : '';
    return t && t !== i.name ? `<span class="desc">${esc(veh + t.charAt(0).toUpperCase() + t.slice(1))}</span>` : '';
  }

  function stepHTML(p) {
    const c = p.pet && p.pet.clock; let more = '';
    if (p.state === 'now' && c) more = `<span>Filed ${short(c.filed)}</span><span>Intervening ${short(c.mid)}</span><span>Ripens ${short(c.ripe)}${c.at ? ', ' + clock(c.at) : ''}</span>`;
    else more = (p.note ? `<span>${esc(p.note)}</span>` : '') + (p.vote ? `<span>${voteLink(p.vote)}</span>` : '') + (p.on ? `<span>${wday(p.on)}</span>` : '');
    return `<li class="${p.state}"><div class="dot" role="img" aria-label="${SAY[p.state]}">${MARK[p.state]}</div><b>${esc(p.label)}</b>${more}</li>`;
  }

  function petRow(p) {
    const c = p.clock, st = Engine.STAGE[p.stage].clo + (p.amdt ? ` (S.Amdt. ${p.amdt})` : '');
    let res = { pending: p.phase === 'ripe' ? 'Ripe, vote pending' : 'Pending', dropped: p.how === 'moot' ? `Moot, ${short(p.on || c.filed)}` : `${p.how === 'withdrawn' ? 'Withdrawn' : esc(p.how)}, ${short(p.on || c.filed)}` }[p.state];
    if (!res) res = p.votes.map(v => `${v.ok ? 'Invoked' : 'Not invoked'} ${v.uc ? 'by unanimous consent' : voteLink(v)}, ${short(v.d)}`).join('<br>') +
      (p.early ? '<br>Ahead of ripening, which takes consent' : p.lag ? `<br>${plural(p.lag, 'session day')} after ripening` : '');
    const cells = [['Question', esc(st)], ['Filed', `${wday(c.filed)}`], ['Intervening day', wday(c.mid) + (c.midPf ? ' (pro forma)' : '')], ['Ripens', wday(c.ripe) + (c.at ? ', ' + clock(c.at) : '') + (c.projected ? ' (projected)' : '')], ['Result', res]];
    return `<tr>${cells.map(([l, v]) => `<td data-l="${l}"><span>${v}</span></td>`).join('')}</tr>`;
  }

  const WORD = { yes: 'agreed to', no: 'rejected', off: 'withdrawn', made: 'made' };
  function logHTML(x) {
    const rows = [];
    x.pets.forEach(p => { rows.push([p.clock.filed, 0, `Cloture petition filed: ${esc(Engine.STAGE[p.stage].clo.replace('Cloture on ', ''))}`]);
      p.votes.forEach(v => rows.push([v.d, v.num || 0, `Cloture ${v.ok ? 'invoked' : 'not invoked'} ${voteLink(v)}`])); });
    x.ev.forEach(e => rows.push([e.d, e.num || (e.src ? 9999 : 0), e.src ? `${esc(e.x)} <small>Press Gallery${e.at ? ', ' + clock(e.at) : ''}</small>` : e.num ? `${esc(e.x || Engine.STAGE[e.s]?.name || 'Vote')} ${e.x ? '(' + WORD[e.o] + ')' : WORD[e.o] || (e.o === 'cyes' ? 'cloture invoked' : 'cloture not invoked')} ${voteLink(e)}` : esc(e.x)]));
    rows.sort((a, b) => a[0] < b[0] ? 1 : a[0] > b[0] ? -1 : b[1] - a[1]);
    const seen = new Set(), list = rows.filter(r => { const k = r[0] + r[2]; return !seen.has(k) && seen.add(k); });
    const li = r => `<li><time datetime="${r[0]}">${wday(r[0])}</time><span>${r[2]}</span></li>`;
    return `<ul class="log">${list.slice(0, 12).map(li).join('')}</ul>` + (list.length > 12 ? `<details><summary>${list.length - 12} earlier entries</summary><ul class="log">${list.slice(12).map(li).join('')}</ul></details>` : '');
  }

  function bodyHTML(x) {
    const i = x.it, n = i.nominees || [];
    const need = i.maj ? 'a simple majority' : '60 votes';
    return `<div class="body"><h3>Path on the floor</h3><ol class="path">${x.path.map(stepHTML).join('')}</ol>
      ${x.pets.length ? `<h3>Cloture petitions (${need} to invoke)</h3><div class="scroll"><table class="stack"><thead><tr><th>Question</th><th>Filed</th><th>Intervening day</th><th>Ripens</th><th>Result</th></tr></thead><tbody>${x.pets.map(petRow).join('')}</tbody></table></div>` : ''}
      ${x.status.sched ? `<h3>Announced schedule</h3>${[...new Set(x.status.sched.map(s => s.x))].map(t => `<p>${esc(t)}</p>`).join('')}` : ''}
      <h3>Floor log</h3>${logHTML(x)}
      ${n.length ? `<h3>Nominees in the package</h3><ul class="names">${n.map(([a, b, c]) => `<li>${esc(a)} <small>${[b, ...(c || '').split(' ').filter(k => CMTE[k]).map(k => CMTE[k][0])].map(esc).join(', ')}</small></li>`).join('')}</ul>` : ''}
      ${cmtes(i).length ? `<h3>Committee${cmtes(i).length > 1 ? 's' : ''} of jurisdiction</h3><p>${cmtes(i).length > 3 ? 'Each nominee’s committee is listed above.' : cmtes(i).map(k => esc(CMTE[k][1].replace(/^the /, ''))).join('; ')}${HOW[i.cmteBy] ? ` <small>${HOW[i.cmteBy]}</small>` : ''}</p>` : ''}
      <p class="links"><a href="${web(i.url)}">View on Congress.gov</a>${x.status.sched ? `<a href="${web(x.status.sched[0].url)}">Schedule notice</a>` : ''}${i.sponsor ? `<span>Sponsor: ${esc(i.sponsor)}</span>` : ''}</p>
      <div class="tagline">${TAGS.filter(t => x.tags[t[0]]).map(t => `<button type="button" data-tag="${t[0]}">${t[1]}</button>`).join('')}${cmtes(i).map(k => `<button type="button" data-cmte="${k}">${CMTE[k][0]}</button>`).join('')}</div></div>`;
  }

  function stamp() {
    const g = new Date(data.generated);
    $('stamp').textContent = `${data.congress}th Congress, session ${data.session}. Last checked ${g.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}`;
  }

  function header(v) {
    const cal = v.cal, live = asOf === today, rec = cal.get(asOf), nxt = cal.after(asOf, 1);
    const pend = v.items.filter(x => x.pending && x.status.code === 'await');
    const nextTxt = nxt ? `${wday(nxt.d)}${nxt.open ? ' at ' + clock(nxt.open) : ''}${nxt.pf ? ', pro forma' : ''}${nxt.known ? '' : ' (projected)'}` : 'not announced';
    const sess = data.days.find(d => d.d === asOf);
    const working = cal.list.find(d => d.d > asOf && !d.pf);
    const w = live && data.voting && v.items.find(x => x.it.id === data.voting.id);
    let s = w ? `Voting now: ${data.voting.clo ? 'cloture on ' : ''}${w.it.name}` : pend.length ? `${plural(pend.length, 'cloture petition')} waiting for a vote` : 'No cloture petitions pending';
    $('state').textContent = s;
    const met = sess && !sess.close ? 'The Senate is in session now.' : rec && rec.past ? (rec.pf ? 'The Senate held a pro forma session with no business.' : stop(`The Senate met${live ? ' today' : ''}, convening at ${clock(rec.open)}`)) : data.days.some(d => d.d < asOf && d.close && d.close.slice(0, 10) >= asOf) ? 'The previous day’s session ran past midnight.' : 'The Senate was not in session.';
    const byDay = {}; pend.forEach(x => { const p = x.pending; if (p.phase !== 'ripe') byDay[p.clock.ripe] = (byDay[p.clock.ripe] || 0) + 1; });
    const rip = Object.keys(byDay).sort().map(d => `${byDay[d]} ${byDay[d] === 1 ? 'ripens' : 'ripen'} ${wday(d)}`).join(', ');
    $('substate').textContent = `${met} Next convenes ${stop(nextTxt)}${rip ? ' ' + rip + '.' : ''}` + (live && !pend.length && !working && !(sess && !sess.close) ? ' No legislative business is scheduled. Pick an earlier day to replay the floor.' : '');
    stamp();
    $('date').value = asOf; $('date').min = data.days[0].d; $('date').max = today;
    $('today').disabled = live;
    const days = shown(cal);
    $('prev').disabled = !days.some(d => d.d < asOf); $('next').disabled = !days.some(d => d.d > asOf && d.d <= today);
    strip(days, cal);
  }

  // Sessions that ran past midnight get an extra display day for the next date's votes.
  // It is not a new convening, so the engine never counts it toward ripening.
  function shown(cal) {
    const extra = data.days.filter(d => d.close && d.close.slice(0, 10) > d.d && !cal.get(d.close.slice(0, 10)))
      .map(d => ({ d: d.close.slice(0, 10), spill: true }));
    return cal.list.concat(extra).sort((a, b) => a.d < b.d ? -1 : 1);
  }

  function strip(days, cal) {
    let k = days.findIndex(d => d.d >= asOf); if (k < 0) k = days.length - 1;
    const from = Math.max(0, Math.min(k - 4, days.length - 9)), cells = days.slice(from, from + 9);
    const c = k - from;
    // Keep the chosen day visible when narrow screens show only 5 or 3 cells.
    const keep = n => { const a = Math.max(0, Math.min(c - (n >> 1), cells.length - n)); return i => i >= a && i < a + n; };
    const k5 = keep(5), k3 = keep(3);
    $('strip').innerHTML = cells.map((d, i) => {
      const fut = d.d > today, f = {}, r = {}; let nv = 0;
      if (d.d <= asOf || !fut) data.items.forEach(it => {
        it.mot.forEach(m => { if (m.filed === d.d) f[it.id + m.stage] = 1; m.votes.forEach(v => { if (v.d === d.d && v.y != null) nv++; }); });
        it.ev.forEach(e => { if (e.d === d.d && e.y != null) nv++; });
      });
      data.items.forEach(it => it.mot.forEach(m => { if (m.filed <= asOf && Engine.ripen(cal, m.filed).ripe === d.d) r[it.id + m.stage] = 1; }));
      const nf = Object.keys(f).length, nr = Object.keys(r).length;
      const bits = [nf && `${nf} filed`, nr && `${nr} ${d.d <= asOf ? 'ripened' : 'to ripen'}`, nv && plural(nv, 'vote')].filter(Boolean);
      const cls = [d.d === asOf && 'on', d.pf && 'pf', fut && 'fut', !k5(i) && 'far', !k3(i) && 'mid'].filter(Boolean).join(' ');
      return `<li class="${cls}"><button type="button" ${fut ? 'disabled' : `data-day="${d.d}"`} ${d.d === asOf ? 'aria-current="date"' : ''}><b>${wday(d.d)}</b>${d.pf ? '<span>Pro forma</span>' : d.spill ? '<span>After midnight</span>' : ''}${bits.map(b => `<span>${b}</span>`).join('') || (d.pf || d.spill ? '' : `<span>${fut ? 'Announced' : 'No votes'}</span>`)}</button></li>`;
    }).join('');
  }

  function render() {
    const v = Engine.view(data, asOf, asOf === today);
    header(v);
    const win = +$('win').value, q = $('q').value.trim().toLowerCase().replace(/\s+/g, ' ');
    const worked = v.cal.list.filter(d => d.d <= asOf && d.past && !d.pf), floor = win && worked.length > win ? worked[worked.length - win].d : '';
    const squash = s => s.toLowerCase().replace(/[\s.]/g, '');
    const inWin = v.items.filter(x => (x.last >= floor || x.status.code === 'await' || x.status.sched || on.tag.has('idle')) &&
      (!q || (x.it.name + ' ' + x.it.desc + ' ' + (x.it.nominees || []).map(n => n[0]).join(' ')).toLowerCase().includes(q) || squash(x.it.num).startsWith(squash(q))));
    const okKind = x => !on.kind.size || on.kind.has(x.it.kind), okTag = x => [...on.tag].every(t => x.tags[t]),
      okCmte = x => !on.cmte.size || cmtes(x.it).some(c => on.cmte.has(c));
    const kindPool = inWin.filter(okTag).filter(okCmte), cmtePool = inWin.filter(okKind).filter(okTag), list = cmtePool.filter(okCmte);
    const chip = (attr, id, label, n, sel, cls) => `<button type="button" class="${cls || ''}" id="${attr}-${id}" data-${attr}="${id}" aria-pressed="${sel}">${label}<i>${n}</i></button>`;
    $('kinds').innerHTML = Object.keys(KINDS).map(k => chip('kind', k, KINDS[k][1], kindPool.filter(x => x.it.kind === k).length, on.kind.has(k), k)).join('');
    const nc = c => cmtePool.filter(x => cmtes(x.it).includes(c)).length;
    $('cmtes').innerHTML = Object.keys(CMTE).sort((a, b) => CMTE[a][0].localeCompare(CMTE[b][0])).filter(c => nc(c) || on.cmte.has(c)).map(c => chip('cmte', c, CMTE[c][0], nc(c), on.cmte.has(c))).join('');
    $('cmtes').hidden = $('cmtelabel').hidden = !$('cmtes').innerHTML;
    $('tags').innerHTML = TAGS.map(([t, l]) => chip('tag', t, l, list.filter(x => x.tags[t]).length, on.tag.has(t))).join('');
    // What is switched on stays visible, and removable, while the panel is closed.
    const used = [...[...on.kind].map(k => ['kind', k, KINDS[k][1]]), ...[...on.tag].map(k => ['tag', k, TAGS.find(t => t[0] === k)[1]]), ...[...on.cmte].map(k => ['cmte', k, CMTE[k][0]])];
    $('active').innerHTML = used.map(([a, k, l]) => `<button type="button" data-${a}="${k}" data-used aria-label="Remove filter: ${l}">${l}<i aria-hidden="true">×</i></button>`).join('') +
      (used.length || q ? '<button type="button" class="clear" data-clear data-used>Clear all</button>' : '');
    $('count').textContent = plural(list.length, 'item') + (win ? ` active in the last ${win} session days` : ' this session');
    const byCmte = $('group').value === 'cmte', rank = x => GROUPS.findIndex(g => g[0] === x.status.code);
    // Grouped by committee, an item with two or three committees shows under each; packages get their own section.
    const wide = x => cmtes(x.it).length > 3, sets = !byCmte ? GROUPS.map(g => [...g, x => x.status.code === g[0]])
      : [...Object.keys(CMTE).sort((a, b) => CMTE[a][0].localeCompare(CMTE[b][0])).filter(c => !on.cmte.size || on.cmte.has(c)).map(c => [c, CMTE[c][0], '', x => !wide(x) && cmtes(x.it).includes(c)]),
        ['', 'Several committees', 'Packages of nominees from different agencies.', wide], ['', 'No committee', '', x => !cmtes(x.it).length]];
    $('board').innerHTML = sets.map(([code, title, sub, test]) => {
      const g = list.filter(test);
      if (!g.length) return '';
      if (byCmte) g.sort((a, b) => rank(a) - rank(b) || b.last.localeCompare(a.last));
      else g.sort((a, b) => code === 'await' ? (a.pending.clock.ripe + (a.it.kind === 'nomination')).localeCompare(b.pending.clock.ripe + (b.it.kind === 'nomination')) : b.last.localeCompare(a.last));
      return `<section class="group"><h2>${title} <span>${g.length}</span></h2>${sub ? `<p>${sub}</p>` : ''}${g.map(cardHTML).join('')}</section>`;
    }).join('') || '<p class="empty">Nothing matches. Clear a filter or widen the range of session days.</p>';
    const h = asOf === today ? '' : '#' + asOf;
    loadLog();
    if (location.hash !== h) history.replaceState(null, '', h || location.pathname + location.search);
  }

  // ---- the day's running log ----
  let log = null, logFor = '', allLog = false, moreLog = false;
  const KEY = /vot(e|ing)|cloture|confirm|passed|passage|convened|adjourn|recess|agreed to|adopted|consent|proceed|withdr/i, TALK = /^Senators? [\w ,.'’()-]*?(spoke|paid tribute|honored|gave|discussed)\b(?!.*(consent|cloture))/i;
  async function loadLog() {
    // After midnight the entries still sit in the log of the day the session began.
    const d = (data.logs || []).filter(x => x <= asOf).pop();
    const near = d && (asOf === today || Engine.add(d, 1) >= asOf) ? d : '', key = near + (near === data.logs?.at(-1) ? data.live + data.generated : '');
    if (key === logFor) return drawLog();
    logFor = key;
    try { log = near ? await (await fetch(`log/${near}.json`, { cache: 'no-cache' })).json() : null; } catch (e) { log = null; }
    if (logFor === key) drawLog();
  }
  function drawLog() {
    const f = $('feed'); f.hidden = !log; if (!log) return;
    const rows = log.entries.filter(e => e.d <= asOf).reverse(), pick = allLog ? rows : rows.filter(e => KEY.test(e.x) && !TALK.test(e.x)), n = moreLog ? pick.length : 5;
    const now = log.d === today || (asOf === today && data.days.some(d => d.d === log.d && !d.close));
    f.innerHTML = `<div class="feedhead"><h2>${now ? 'Today on the floor' : (asOf === today ? 'Last session, ' : 'Floor log, ') + wday(log.d)}</h2>
      <button type="button" id="alllog" aria-pressed="${allLog}">Include speeches</button></div>
      ${pick.length ? `<ul class="log feedlog">${pick.slice(0, n).map(e => `<li><time datetime="${e.d}T${e.t}">${e.d !== log.d ? short(e.d) + ', ' : ''}${clock(e.t)}</time><span>${esc(e.x)}${e.more.length ? `<details><summary>Details</summary>${e.more.map(m => `<p>${esc(m)}</p>`).join('')}</details>` : ''}</span></li>`).join('')}</ul>` : '<p>Nothing logged yet.</p>'}
      <p class="links">${pick.length > 5 ? `<button type="button" id="morelog">${moreLog ? 'Show fewer' : `Show all ${pick.length} entries`}</button>` : ''}<a href="${web(log.url)}">Senate Press Gallery log</a></p>`;
  }

  function go(d) { if (d !== asOf) moreLog = false; asOf = d > today ? today : d < data.days[0].d ? data.days[0].d : d; render(); }
  function busiest() {   // most recent day with the largest number of petitions pending
    let best = [0, asOf];
    data.days.slice(-60).forEach(d => { const n = data.items.reduce((s, i) => s + i.mot.filter(m => m.filed === d.d).length, 0); if (n >= best[0]) best = [n, d.d]; });
    return best[1];
  }
  const flip = (set, k) => set.has(k) ? set.delete(k) : set.add(k);

  document.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b || !data) return;
    const s = b.dataset, id = b.id;
    if (id === 'filters') { const o = b.getAttribute('aria-expanded') !== 'true'; b.setAttribute('aria-expanded', o); $('panel').inert = !o; return; }
    if (id === 'alllog' || id === 'morelog') { if (id === 'alllog') allLog = !allLog; else moreLog = !moreLog; drawLog(); $(id)?.focus({ preventScroll: true }); return; }
    if (s.open) flip(open, s.open); else if (s.day) return go(s.day);
    else if (s.kind) flip(on.kind, s.kind); else if (s.tag) flip(on.tag, s.tag); else if (s.cmte) flip(on.cmte, s.cmte);
    else if ('clear' in s) { on.kind.clear(); on.tag.clear(); on.cmte.clear(); $('q').value = ''; }
    else if (id === 'today') return go(today); else if (id === 'busy') return go(busiest());
    else if (id === 'prev') return go(shown(Engine.calendar(data)).filter(d => d.d < asOf).pop().d);
    else if (id === 'next') return go(shown(Engine.calendar(data)).find(d => d.d > asOf).d);
    else return;
    render();
    const again = 'used' in s ? $('filters') : s.open ? document.querySelector(`[data-open="${CSS.escape(s.open)}"]`) : id && $(id);
    if (again) again.focus({ preventScroll: true });
  });
  $('q').addEventListener('input', () => data && render());
  $('win').addEventListener('change', () => data && render());
  $('group').addEventListener('change', () => data && render());
  $('date').addEventListener('change', e => e.target.value && go(e.target.value));
  addEventListener('hashchange', () => data && go(location.hash.slice(1) || today));

  async function load(first) {
    try {
      const r = await fetch(picked ? `data-${picked}.json` : 'data.json', { cache: 'no-cache' });
      if (!r.ok) throw new Error(r.status);
      const d = await r.json(), wasLive = asOf === today;
      const same = () => JSON.stringify({ ...d, generated: 0 }) === JSON.stringify({ ...data, generated: 0 });
      if (!first && (picked || today === eastern()) && same()) { data.generated = d.generated; stamp(); return; }
      data = d; today = eastern();
      if (picked) { const z = d.days[d.days.length - 1]; today = z.close ? z.close.slice(0, 10) : z.d; }
      else current = `${d.congress}-${d.session}`;
      sessions(d.sessions || []);
      const h = location.hash.slice(1);
      go(first && /^\d{4}-\d\d-\d\d$/.test(h) ? h : first || wasLive ? today : asOf);
    } catch (err) {
      if (first) $('board').innerHTML = '<p class="empty">Floor records could not be loaded. Try reloading in a minute.</p>';
    }
  }
  function sessions(list) {
    if (picked) return;      // an archived file only knows the sessions before it
    $('past').hidden = list.length < 2;
    $('session').innerHTML = list.map(s => { const [c, n] = s.split('-').map(Number); return `<option value="${esc(s)}">${1786 + 2 * c + n} (${c}th Congress)</option>`; }).join('');
    $('session').value = picked || current;
  }
  $('session').addEventListener('change', e => { picked = e.target.value === current ? '' : e.target.value; open.clear(); history.replaceState(null, '', location.pathname); load(true); });
  load(true);
  setInterval(() => document.hidden || load(false), 30000);
  document.addEventListener('visibilitychange', () => document.hidden || !data || load(false));
}
