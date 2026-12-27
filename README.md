# Senate floor tracker

Tracks bills and nominations on the U.S. Senate floor and follows each cloture petition from filing to ripening to vote.

    python3 serve.py        # http://localhost:8119, checks every minute on days the Senate sits

Needs only Python 3.9+. No packages, no API keys.

| File | Role |
| --- | --- |
| `update.py` | Downloads Senate records and writes `site/data.json`. Facts only. |
| `press.py` | Reads the Senate Daily Press Gallery's running log and fills in what senate.gov has not posted yet. |
| `committees.py` | Committee of jurisdiction for each item. Corrections go in its `BY_HAND` table. |
| `serve.py` | Local web server plus the refresh loop. |
| `site/engine.js` | Session calendar, ripening, status, path and tags, computed as of any date. |
| `site/app.js`, `style.css`, `index.html` | The page. |
| `tests/run.sh` | Engine checks, a backtest of the ripening rule, midday snapshots, and `holdout.py`, which rebuilds every 2026 sitting from the Press Gallery log alone and compares it with the official record. |

**Live layer.** On sitting days the Press Gallery log is checked about every 45 to 60 seconds, the cloture table, roll calls and convening times every 4 minutes, floor activity and schedule posts every 15. Official records always win: a log entry is used only until senate.gov has the same event, and carries `src: "press"` until then. To see a past day as it stood at a given minute: `python3 tests/midday.py 2026-12-16T15:20 /some/new/folder`, then serve that folder.

**Committees.** Official Senate referrals are used where published (GovInfo for measures, senate.gov for nominations). senate.gov drops the referral once a nominee is confirmed, so those are matched by agency. Bills never referred in the Senate, or whose text was replaced, are matched by subject in `BY_HAND`; a new legislative vehicle shows no committee until it is added there.

**Hosting.** Two free pieces:

- `.github/workflows/update.yml` runs `update.py` on GitHub and publishes `site/` to Cloudflare (`wrangler.jsonc`). It has its own 15-minute backup schedule, and saves history to the repository weekly.
- `clock/` is a small Cloudflare Worker that wakes every minute and starts that workflow when the Press Gallery log changes, or every 10 minutes on days the Senate sits.

`history.tar.gz` holds this session's records so far, so a first run does not hit senate.gov with hundreds of requests; its bot protection answers bursts with 403s.

Secrets live in GitHub (`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`) and Cloudflare (`GITHUB_TOKEN` on the clock), never in these files.

**Ripening.** The first day the Senate sits after filing is the intervening day; the petition ripens one hour after convening on the next day it sits. Pro forma days count. Days not yet announced are projected as weekdays outside the published recess calendar and labelled "projected".

**Limits.** The Press Gallery types its log by hand: entries can lag, contain slips or be missing. Votes set by unanimous consent can come before or after ripening. Announced votes are parsed from the Senate Democratic floor office's nightly posts. Measures passed by unanimous consent with no petition or roll call are left out.
