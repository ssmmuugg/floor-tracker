// Free-plan Workers get 10 ms of CPU, too little to parse Senate records, so this only decides
// whether an update is due and asks GitHub Actions to do it.
const LOG = 'https://www.dailypress.senate.gov/wp-json/wp/v2/posts?per_page=4&_fields=modified_gmt';
const UA = { 'User-Agent': 'senate-floor-tracker' };

export function due(status, newest, now) {
  if (!status) return 'no published status';
  const age = (now - Date.parse(status.generated)) / 60000;
  if (age < 2) return '';                       // the last run has only just published
  if (newest && newest > status.newest) return 'new Press Gallery entry';
  const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
  const sits = status.open || status.sits.includes(today);
  return age >= (sits ? 10 : 120) ? 'routine refresh' : '';
}

async function json(url) {
  try {
    const r = await fetch(url, { headers: UA });
    return r.ok ? await r.json() : null;
  } catch (e) { return null; }
}

export default {
  async scheduled(event, env) {
    const [status, posts] = await Promise.all([json(env.SITE + '/status.json'), json(LOG)]);
    const why = due(status, posts && posts.map(p => p.modified_gmt).sort().pop(), event.scheduledTime);
    if (!why) return;
    const r = await fetch(`https://api.github.com/repos/${env.REPO}/actions/workflows/update.yml/dispatches`, {
      method: 'POST',
      headers: { ...UA, Authorization: `Bearer ${env.GITHUB_TOKEN}`, Accept: 'application/vnd.github+json' },
      body: JSON.stringify({ ref: 'main' })
    });
    console.log(why, r.status);
    if (!r.ok) throw new Error('GitHub refused the run: ' + r.status);
  }
};
