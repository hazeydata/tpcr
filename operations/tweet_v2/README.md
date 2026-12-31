# Tweet v2: forecast card and observed reply

Locked design from tpcr-meta PR #12 (`cycles/2026-10-24-forecast-tweet-theme/`). Go-live cycle:
tpcr-meta `cycles/2026-10-26-tweet-v2-golive/`. Closed row: `cycles/2026-10-26-tweet-v2-closed-row/`.

## Forecast card layout (Option A)
Approved by Fred Dec 16 2026, 6:26 PM ET ("Approve and switch"). Text is at least 44 CSS px (33 px at 1200 wide). Each park row has
the park name, its forecast WTI and a wide horizontal plot with a shaded box for the park's own normal range on a shared 10–35 scale,
with tick labels along the bottom (axis note "shaded box = park's normal range"). The qualifier sits under the park name (class
`pqual`) only when it is `Quieter than normal` or `Busier than normal`. The standalone `Normal` qualifier is dropped: a normal park
has no qualifier line, the name is centred in its row, and the alt text omits it. `Closed` rows are kept. The animation
(`anim_forecast.js`) builds up the same Option A elements. `tests/test_tweet_v2_option_a.py` covers the card and the tweet text.

## Observed reply card layout (Option A, label-trimmed)
The observed (scorecard reply) card uses the same Option A style as the forecast card (TPCR-X-LAYOUT-2026-12-16), so the
two posts read as a pair. Text is at least 44 CSS px; the headline is 64 px. Under the kicker (`Observed · <date>`) and
headline, each park row has the park name, the observed WTI in large type with the forecast WTI in small muted type beside
it, and a diverging bar of observed minus forecast on the right (x 880–1552) on a fixed −20 to +20 scale (a gap beyond ±20
refuses the build), with a vertical zero line. Each bar is labelled with its gap just outside the bar end, or just inside it
when the label would not fit within the plot (e.g. Animal Kingdom −16.1 on Dec 15). A `Closed` row shows the park name and
`Closed` only (no numbers, no bar).

Label trim (Fred, Dec 17 2026: trim requested 9:35 AM ET, cropped version chosen 11:49 AM ET, ticket
TPCR-OBSERVED-LABEL-TRIM-2026-12-17): the card has no direction labels, no scale numbers and no bottom key. The HTML is still
rendered at 1600x900; `build_day.sh` crops the observed PNG and MP4 to 1600x880 (top-left origin, the empty bottom 20 px is
dropped) and `render_anim.sh` takes the output height as its optional 7th argument (`CROP_H`). The forecast card stays 1600x900.
The alt text is unchanged and still describes the diverging bar on a fixed −20 to +20 scale.

The animation (`anim_reply.js`, timeline A) fades in the header and row lines, then names and forecast numbers, grows the
zero line, then grows each bar from zero while its gap label counts and the observed number counts from the forecast to the observed value; it settles by about 5.1 s
and its last frame equals the static card (both cropped to 1600x880). Closed rows are static. `tests/test_tweet_v2_observed_option_a.py` covers the card.

## Timing rule
Fred: "we never post about today... always posting about tomorrow or yesterday".
For park day D:
- **Forecast** posts at 4 PM ET on D-1 (`operations/scripts/wti_predicted_tweet.py`, default D = today + 1).
- **Observed reply** posts at 8:30 AM ET on D+1 (`operations/scripts/wti_observed_tweet.py`, default D = today - 1),
  as a reply to D's forecast tweet. The tweet ID comes from `tweet_state.json` `predicted[D].tweet_id`
  (or `last_predicted` when its `reference_date` is D). No forecast tweet for D means no reply.

## Files
| File | Job |
|---|---|
| `cards.py` | Static card HTML + alt text + `*.meta.json` from Step 14 content (`predicted_D.json`, `observed_D.json`) and `wti.parquet` history (each park's own p25–p75 since Jan 2022). Refuses on wrong date, non-ready status or a missing park. |
| `build_day.sh` | Runs `cards.py`, runs the font gate (see Fonts), screenshots PNGs (headless Chrome), renders the MP4s, checks the last frame equals the static PNG. No network. |
| `fonts.py`, `fonts/` | Bundled Space Grotesk + Geist Mono (SIL OFL 1.1, provenance in `fonts/README.md`): sha256 check, data-URI `@font-face` for `cards.py`, and the font probe `build_day.sh` renders (`probe-html`, `check-png`). |
| `render_anim.sh`, `anim_forecast.js`, `anim_reply.js` | 30 fps frames -> H.264 MP4 (about 7 s), 1600x900 unless the optional 7th argument `CROP_H` crops it (observed card: 880) in the same encode. Portable to macOS/BSD: the frame count is compared as a number (BSD `wc -l` pads with spaces); a short render fails with `missing frames: GOT of N`. Tested by `tests/test_render_anim.py` (stub Chrome/ffmpeg): `-vf crop=1600:CROP_H:0:0` is passed only when `CROP_H` is given; an exact count passes; one frame too many, one too few after a successful render step, or a failed frame render all fail and write no MP4. |
| `tweet_copy.py` | New-format tweet text (see Tweet text below), from `F-D.meta.json` / `R-D.meta.json`. Over 280 (X weighted) returns None -> silent. |
| `park_status.py` | `open` / `closed` / `unknown` per park. `closed` only from the hand-filled `data/closures.csv`; `open` from `dimparkhours.csv` official rows; else `unknown`. |
| `headline_copy.py` | Every fallback headline ("All open parks normal", "<Park> normal", "All open parks within 3 of forecast", and the all-four lines). Final copy from Lindsay; `cards.py` takes them only from here. |

Scripts find `build_day.sh` via `TPCR_TWEET_V2_DIR` (default: `operations/tweet_v2` in this checkout).
Data source (no defaults; `tweet_v2.py`, `wti_observed_tweet.py` and `wti_predicted_tweet.py` stop with `<NAME> is not set` if one is needed and unset): `TPCR_SSH_HOST` (ssh target for the data host),
`TPCR_CONTENT_DIR` (Step 14 content dir there; not needed with `--content-dir`), `TPCR_WTI_PARQUET` (wti.parquet path there; not needed with `--history`).
With `TPCR_SSH_HOST` unset (the Mini, where the pipeline writes locally) there is no ssh/scp: content is read from the local `TPCR_CONTENT_DIR` and the parquet from the local `TPCR_WTI_PARQUET`.
An unset var or a missing path stops the run with `config_missing: <NAME> is not set` / `config_missing: <NAME> path does not exist: <path>`. The old-format reply render (`tweet_v1_legacy.py`) still needs `TPCR_SSH_HOST`.
Env for `build_day.sh`: `PY` (python with pandas + pyarrow), `PYIMG` (python with Pillow, default `PY`), `CHROME`, `FFMPEG`.

## Fonts
The cards use Space Grotesk and Geist Mono, bundled in `fonts/` (SIL OFL 1.1). Headless Chrome silently renders a
missing font in its default serif, so the cards never rely on installed fonts:
- `cards.py` embeds both files as base64 data-URI `@font-face` rules (with `<meta charset="utf-8">` ahead of them), so
  the HTML is self-contained and carries the same font bytes everywhere (`render_anim.sh` copies it to a temp dir);
  pixels match only for the same Chrome build and fontconfig/OS font setup. It
  refuses to build (`REFUSING TO BUILD: font_bundle_invalid ...`) if a font file is missing or its sha256 differs.
  `sans-serif` / `monospace` fallbacks are only a safety net.
- Font gate: before the first screenshot, `build_day.sh` renders `fonts.py probe-html` with the same Chrome and flags
  and reads it with `fonts.py check-png`. Unless both families really rendered it exits 3 with
  `font_unresolved: <families> (requested font did not load in Chrome; refusing to build a card in a fallback font)`
  and builds no PNG or MP4. Since TPCR-JAN-03 the tweet jobs then post the same text without the card when the
  card's meta file was written, and alert to the local alert file (see TPCR-JAN-03 below). If no text can be built,
  the run is a skip and alerts.
- Updating a font: replace the file in `fonts/`, then update its sha256 (and weight range if it changed) in `fonts.py`
  `FONTS` and in `fonts/README.md`.

## Scheduling (Mac Mini launchd)
Two launchd jobs in `~/Library/LaunchAgents/` run the repo scripts from a separate clean checkout `~/tpcr-tweet`
(rulings, relayed by chief: Fred, Oct 30 2026 1:06 PM ET, "Repoint the tweet jobs to the repo's scripts"; 1:26 PM ET,
"Use a separate clean checkout at ~/tpcr-tweet for the tweet jobs"). They share the pipeline checkout's venv
`~/theme-park-crowd-report/.venv`; the pipeline checkout itself is not used by the tweet jobs:

| Label | When (ET) | ProgramArguments |
|---|---|---|
| `com.hazeydata.tpcr-tweet-observed` | 08:30 | `~/theme-park-crowd-report/.venv/bin/python ~/tpcr-tweet/operations/scripts/wti_observed_tweet.py` |
| `com.hazeydata.tpcr-tweet-predicted` | 16:00 | `~/theme-park-crowd-report/.venv/bin/python ~/tpcr-tweet/operations/scripts/wti_predicted_tweet.py` |

- Interpreter: `~/theme-park-crowd-report/.venv/bin/python` (Python 3.12, pandas + pyarrow). `WorkingDirectory` is `~/tpcr-tweet`; the scripts find
  `build_day.sh`, `config/` and `data/closures.csv` from their own path, so the cwd only matters for logs.
- Env names the scripts read (values come from the plist or `~/.env`, never from this repo): `TWITTER_CONSUMER_KEY`,
  `TWITTER_CONSUMER_SECRET`, `TWITTER_ACCESS_TOKEN`, `TWITTER_ACCESS_TOKEN_SECRET`, `DISCORD_BOT_TOKEN`, `TPCR_SSH_HOST`,
  `TPCR_CONTENT_DIR`, `TPCR_WTI_PARQUET`, optional `TPCR_PARK_HOURS`, `TPCR_CLOSURES`, `TPCR_TWEET_V2_DIR`, `PY`, `PYIMG`,
  `CHROME`, `FFMPEG`, `TPCR_REMOTION_DIR` (old-format reply until Nov 1), `TPCR_TWEET_FORMAT_CONFIG`, the guard's `TPCR_TWEET_CHECKOUT` / `TPCR_TWEET_PYTHON`, and the dry-run switch `TPCR_TWEET_DRY_RUN`, and `TPCR_DISCORD_CTA_REPLY` (observed job only; exactly `1` enables the Discord CTA reply, unset or anything else = off; see "Discord CTA reply").
- `TPCR_TWEET_DRY_RUN` (compared as the exact string, no trimming or case folding; `--dry-run` always gives a dry run):

  | `TPCR_TWEET_DRY_RUN` | run |
  |---|---|
  | unset | live |
  | `0` | live |
  | anything else, including `1`, `` (empty), ` 0`, `false`, `true` | dry |

  The plists keep `TPCR_TWEET_DRY_RUN=1` until a manual dry run shows the new format.
- The old `~/hazeydata/scripts/wti_{observed,predicted}_tweet_local.py` are not in this repo and print coloured circles
  (`crowd_bar`). They are the rollback target only.
- Guard (`operations/scripts/tweet_guard.py`, config `config/tweet_guard.json`): a live run is allowed only if no crontab
  line runs `wti_*_tweet.py` and every loaded tweet label runs exactly the expected command, read from the `arguments`
  block of `launchctl print gui/<uid>/<label>`: `<python> <checkout>/operations/scripts/wti_observed_tweet.py` for
  `com.hazeydata.tpcr-tweet-observed`, `.../wti_predicted_tweet.py` for `com.hazeydata.tpcr-tweet-predicted`, and nothing
  else. The `arguments` block must appear exactly once and every argument must be a literal absolute path: launchd does not
  expand `~` and does not resolve relative paths against the guard's cwd, so `~/...`, `python` or
  `operations/scripts/...` block. The `program` line, if present, must be that same `<python>`, compared like `argv[0]` (launchd
  execs `program`, not `argv[0]`; directories are resolved but the file name is not followed, so a link to it or its target
  does not count); any other `program` blocks, read fail-closed:
  any case, any whitespace, an empty value or a bare `program` key all block. `<checkout>` is `checkout` in the config (`~/tpcr-tweet`) or `TPCR_TWEET_CHECKOUT`; `<python>` is `python` in the
  config (`~/theme-park-crowd-report/.venv/bin/python`) or `TPCR_TWEET_PYTHON` (a relative value is taken inside the checkout).
  Paths are compared resolved: symlinked directories and `..` are resolved, but the python's own name is not followed, so a
  job running the venv's target interpreter directly does not match. Anything else exits 3 and posts nothing:
  `launchd_runs_local_script` (a `wti_*_tweet_local.py`), `launchd_unexpected_program` (another program or `program` line, wrong script or
  python, extra arguments, a repeated `arguments` block, a `~` or relative path), `launchd_job_no_arguments` (no `arguments` block), `launchctl_unreadable` / `crontab_unreadable`
  (including a non-zero exit), `legacy_cron_active`. A label that isn't loaded (manual run) is fine.
  `python3 operations/scripts/tweet_guard.py status` prints each label as `runs repo script`, `runs local script`,
  `runs unexpected program`, `no program arguments` or `not loaded`, the expected command, then `allowed_post: yes|no`;
  `check` exits 0 or 3. If launchd runs a checkout other than the default, the job (and any manual `check`) must have
  `TPCR_TWEET_CHECKOUT` set to it.

## Emoji scope
No coloured-circle emojis (🟢🟡🟠🔴🔵⚪⚫) appear in the new-format code: `operations/tweet_v2/`, `operations/scripts/tweet_v2.py`, `tweet_format.py`, `tweet_guard.py`, `tweet_note.py`. The legacy code still has them and is unchanged: `crowd_bar` in `wti_predicted_tweet.py:174` and `wti_observed_tweet.py:214` (neither file calls its own `format_tweet`), `tweet_v1_legacy.py:19` (used only by `reply_old_format`), and `scripts/post_{predicted,observed}_tweet.py`. The old-format reply path ends at `old_retires` (2026-11-01 00:00 ET in `config/tweet_format.json`, enforced in `tweet_format.reply_format`, `tweet_format.py:153`). Nothing in the repo retires `scripts/post_*_tweet.py`. The two tweet launchd jobs run the repo scripts (see Scheduling); the guard refuses a live post while either still points at a `_local` script. Whether `scripts/post_*_tweet.py` are scheduled anywhere else is not visible from the repo.

## Format transition (TPCR-TWEET-RESTYLE-CUTOVER, Fred Oct 27 2026)
A parallel transition. The window lives only in `config/tweet_format.json` (read by `operations/scripts/tweet_format.py`):
`first_new_run` 2026-10-29 16:00 ET, `old_retires` 2026-11-01 00:00 ET (both moved +24h from Oct 28 16:00 / Oct 31 00:00). First new-format reply: Oct 31 08:30 ET. Overlap: Oct 29, 30, 31.
- **Originals:** `wti_predicted_tweet.py` posts only the new format. A live run before `first_new_run` logs
  `skipped_before_cutover` and posts nothing (exit 0). Each post is tagged `new` in `predicted[D].format` and in the store.
- **Store:** `tweet_formats.json` next to `tweet_state.json` (`{tweet_id: {format, kind, reference_date, posted_at}}`), written
  atomically by both scripts after each post (replies too). A failed write is logged, never fatal.
- **Replies:** `wti_observed_tweet.py` reads the original's format (`tweet_format.reply_format`). Before `old_retires`: an original
  posted before `first_new_run` is old; otherwise its tag; untagged = by its `posted_at`; nothing known = old. From `old_retires` on:
  always new, with a `NOTE untagged original` log line when the original had no tag. A missing or corrupt store (or state file)
  never raises; it falls back as above. A naive `now` is taken as ET (America/Toronto).
- **Config failure:** a missing or corrupt `config/tweet_format.json` (unreadable, bad JSON, missing key, or a date without a UTC
  offset) does not crash either script at import. `tweet_format` logs `ERROR tweet_format: config ... unusable` to stderr, sets
  `CONFIG_ERROR`, and treats the old format as already retired: **every reply is new** (reason `config missing/invalid:
  everything new`), the one exception to "a reply uses its original's format". Because `first_new_run` is then unknown, the
  4 PM new-format original run is **skipped** (stdout `skipped_bad_config`, `ERROR ...` on stderr, nothing posted) until the
  tag store or `tweet_state.json` already records a new-format predicted original. So a broken config never posts a new
  original before Oct 29 16:00 ET. **Worst case:** if the config is already broken at Oct 29 16:00, that first new original
  and every later 4 PM original are skipped (a skip records nothing, so it never recovers by itself); skips continue until
  the config is fixed, and fixing the config resumes the next 4 PM run. Each skip calls `tweet_v2.raise_alert`, which prints one alert naming
  the config path and that the forecast original was skipped, and appends it to the local alert file without needing
  `DISCORD_BOT_TOKEN`. If the file cannot be written, stderr gets `ERROR: alert file write failed (<type>)` and the run
  still prints `skipped_bad_config` and exits 0. `post_discord` in `wti_predicted_tweet.py` raises on any non-2xx.
  Only the forecast success notice and the warning for a normal forecast post accepted without an id still use
  `safe_alert` to send to Discord; `safe_alert` logs `ERROR: Discord alert failed (<type>); run outcome unchanged`. Once a new
  original is recorded, a later broken config does not stop the forecast.
- **Old reply:** `operations/scripts/tweet_v1_legacy.py`: the pre-v2 Remotion `DailyWTIAll` video rendered on the data host
  (`TPCR_SSH_HOST`, `TPCR_REMOTION_DIR`; no defaults) and the pre-v2 reply text, now with alt text (each park's WTI and crowd label; the opening line mentions labels only for parks that have one). A dry run renders nothing and
  writes `dry_run.json` with `"format": "old"`. Delete it (and this section's old branch) after Nov 1 2026 00:00 ET.
- **Migration:** `python3 operations/scripts/tweet_format.py --migrate <tweet_state.json> [--dry-run]` tags every untagged tweet in
  the state file by `posted_at` (idempotent). Runs outside a checkout set `TPCR_TWEET_FORMAT_CONFIG` to the config path.

## Posting
1. Guard (`tweet_guard.enforce(tweet_guard.preflight)`, see Scheduling) runs first on every live run; blocked = exit 3, nothing built or posted.
2. Validate `data/closures.csv` (or `--closures` / `TPCR_CLOSURES`). Missing file, wrong header, unknown park, bad date or a
   non-https `source_url` = exit 1 plus an alert to the local alert file, before anything is built or posted.
3. No ready content = `skipped_no_data`: exit 0, nothing posted. Streak kept in `no_data_streak.json` next to `tweet_state.json`
   (per kind, consecutive reference days). TPCR-JAN-03: every `skipped_no_data` run alerts to the local alert file, including the first.
   A day with fresh content clears the streak.
   Dry runs log it but write no streak state. Crashes and API errors (upload, alt text, tweet) still exit 1.
4. Freshness (AC 16): the forecast posts only if the content's `generated_at` is within 36h of the run (final, R5 closed OQ-6) and its
   ET date is on or after D - 1; missing or unparseable `generated_at` counts as stale. A naive `generated_at` (what s14_content
   writes, e.g. `2026-11-01T06:17:51.720703`) is read as Mini-local America/Toronto; aware values keep their offset (rev7h).
   The reply posts only if the last `park_date` of `wti.parquet`'s observed rows (`source = 'historical'`, `wti` non-null)
   equals D, i.e. D's observed rows exist. Forecast rows (`source = 'forecast'`, which run years ahead) are ignored (rev7h). Otherwise `skipped_stale`: exit 0, one alert to the local alert file, nothing built or posted.
5. Unreadable `--park-hours` file (AC 2a): every park `unknown` (silent, never Closed) and one `park_hours_unreadable` alert per run.
6. Build the card. TPCR-JAN-03 replaces the Oct 26 "stay silent" rule for card failures: if the card fails but its
   meta file exists, the same text is posted without the card (observed: as a reply, only when the forecast tweet to
   reply to exists). If no text can be built, or the observed reply has no forecast tweet, the run is a skip and alerts.
7. Upload the MP4 (v1.1 chunked INIT/APPEND/FINALIZE), then set alt text with `POST /1.1/media/metadata/create.json`
   `{media_id, alt_text:{text}}`. Alt text failure = no tweet (fail closed).
8. Post (v2 tweets), save `predicted[D]` / `observed[D]` in `tweet_state.json`. A second run for the same D posts nothing (#468).

## Tweet id, state and links (rev7i, TPCR-TWEET-LOCAL)

- **Id parsing:** both jobs' `post_tweet` read the id with `tweet_v2.tweet_id_from_response` / `parse_tweet_id`: X API v2
  `{"data": {"id": "...", "text": "..."}}` (also a tweepy-style object with `.data`, or a bare v1.1 `id`/`id_str`). Non-2xx =
  failed post: `Twitter API error ...`, `:x:` alert, exit 1, nothing saved (unchanged).
- **Posted but no id:** 2xx with no readable id returns `tweet_v2.ID_MISSING`. That is a successful post: the job saves
  `observed[D]` / `predicted[D]` with `tweet_id: null, id_missing: true` (so a re-run never posts twice; the idempotency
  check is `tweet_v2.already_posted`), sends one `:warning: ... posted, id missing` alert and exits 0.
- **Recording a missed id:** `python3 operations/scripts/tweet_state_record.py --kind observed --date D --tweet-id ID
  [--reply-to ID] [--state-file PATH]` writes the entry with the job's own `save_state` (same file, same format; `posted_at` from
  the id's snowflake time) and tags it in `tweet_formats.json`. Same id again = `unchanged`, nothing written; a different id
  already recorded = exit 1, untouched. It blocks all HTTP, so it can never post. Both jobs' `save_state` prune entries older
  than 14 days but never the day being saved, so a backfill of an older day is kept.
- **Links:** Discord success messages link `https://x.com/HazeyDataFred/status/<id>` (`tweet_v2.status_url`).
- **Alt text:** every MP4 gets alt text via v1.1 `media/metadata/create` (`tweet_v2.set_alt_text`) before the tweet; no alt text = no tweet.

## Edge cases (edge copy v2)
- Headline: `<Park> busy`, `<Park> quiet` or `All four parks normal`; no "today". Exact tie names every tied park in order MK, EP, HS, AK.
- `{lo}–{hi}` is each park's own p25–p75; only the axis label is the shared 10–35 scale.
- E1, E5: no post. E6: a closed park shows one `Closed` row, alt text "<Park> closed"; closed and unknown parks are left out of the
  headline pick and ties (a tie between open parks next to a closed park names both open parks, MK, EP, HS, AK order); with one park open the line names it. Every park closed: no forecast, no reply, log `skipped_all_closed`.
- Closure source (closed-row R3, Fred via chief): only `data/closures.csv`, header `park,date,source_url,note`, committed header-only and
  filled by hand in rare events (hurricane etc.). A park is closed only for a row with its code, the park-local date and an https
  `source_url`. `dimparkhours` is never used for closure: a missing official row stays `unknown`. So in production the closed path
  normally never triggers; it is tested on fixtures. Runs outside a checkout (the Mini copies) must set `TPCR_CLOSURES`.
- One-park-open and all-open fallback headlines: see `headline_copy.py`.
- E4 (late reply), E9 (weekly roll-up) is not built.

## Tweet text (new format)
Forecast, three lines:
```
WDW Crowd FORECAST: Wed, Oct 28
Animal Kingdom busier than normal.
#WDW #DisneyWorld #WaitTimes
```
Line 2 uses each park's card label, in order MK, EP, HS, AK: parks `busier than normal`, then `quieter than normal`, then `closed`.
Chief copy call (Dec 16 2026, TPCR-X-LAYOUT-2026-12-16): the standalone label `Normal` (exact match on the label, never
the "than normal" forms) is dropped, so there is no `<Park> normal.` or `Other parks normal.` part. `Quieter than normal`,
`Busier than normal` and `Closed` are kept, e.g. `Magic Kingdom and Hollywood Studios busier than normal. EPCOT quieter than normal.`
or `Hollywood Studios closed.` When no park is busier, quieter or closed (every park normal) there is nothing to list, so line 2 is the
headline sentence `All four parks normal.` (never empty). Every park closed: no post.

Observed reply:
```
WDW Crowds OBSERVED: Wed, Oct 28
Three parks close to forecast. Animal Kingdom 6.7 quieter.

✅ Magic Kingdom: 21.5 (forecast 20.0)
✅ EPCOT: 18.0 (forecast 20.0)
✅ Hollywood Studios: 22.0 (forecast 20.0)
⏬ Animal Kingdom: 23.3 (forecast 30.0)

Lower WTI = shorter waits.
```
Each park line has a tier by |observed − forecast| (gap rounded to 0.1): ✅ if <= A; ⬇️ quieter / ⬆️ busier if A < miss <= B;
⏬ / ⏫ if > B. A and B are `reply_tier_a` / `reply_tier_b` in `config/tweet_format.json`, set by Fred on Oct 28 2026 to A = 3.0, B = 6.0; while unset or invalid
(need 0 < A < B) a new-format reply run logs `skipped_bad_config`, sends one alert to the local alert file, posts nothing and exits 0 (old-format
replies are unaffected). The example above uses A = 2, B = 5 (with the shipped A = 3, B = 6, Animal Kingdom's 6.7 miss is still ⏬). Line 2 counts the open parks within A (`One park` / `Two parks` /
`Three parks close to forecast.`, `No park close to forecast.`, `All four` or `All open parks close to forecast.`) and names the
largest miss. The card headline's on-target rule (`cards.ON_TARGET`) is the same A, read from `reply_tier_a` (Fred, Oct 28 2026 2:57 PM ET), so text and card always agree; with `reply_tier_a` unset or invalid a reply card refuses to build (forecast cards are unaffected).
A closed park's row is `<Park>: closed`. No colour-coded circles. Every text is under 280 by X's weighted count (emoji 2, non-Latin 2; no URL = 23 rule, as the texts carry no URLs);
`tests/test_tweet_text.py` checks every label, tier and closure combination. A reply to an old-format original keeps the old text
(`operations/scripts/tweet_v1_legacy.py`).

## Dry run
Both scripts take `--dry-run` (or `TPCR_TWEET_DRY_RUN` set to anything but unset/`0`, see the table under Scheduling): builds everything, blocks every HTTP call in-process, skips `~/.env` and credentials,
writes no state (no tweet state, no no-data streak). A dry run that reaches the build step writes `dry_run.json`
(would_post, posts_at, text, media, alt text, reply target, guard status; `result: skipped_all_closed` when every park is
closed). Runs that stop before the build write no `dry_run.json`; they only print the log line: `skipped_no_data`,
`skipped_stale` (forecast content, or wti.parquet's observed rows not ending on D), "Already posted" (idempotency guard), and a bad
`closures.csv` (exit 1).

```
python3 operations/scripts/wti_predicted_tweet.py --dry-run --date 2026-10-29 --out /tmp/f29
python3 operations/scripts/wti_observed_tweet.py  --dry-run --date 2026-10-29 --out /tmp/o29
```
Optional: `--content-dir DIR` (local `predicted_D.json`/`observed_D.json` instead of `TPCR_CONTENT_DIR`), `--history wti.parquet`,
`--state-file`, `--park-hours dimparkhours.csv`, `--closures closures.csv`.

## Discord CTA reply (TPCR-DISCORD-GROWTH-001)
**Status: OFF.** Enabling is a separate approved step. `https://discord.gg/2Estr7sbP7` (Fred Nov 19 2026, never expires) is a valid `invite_url`, set in the Mini config at enable. So is the share page `https://hazeydata.ai/theme-park-crowd-report/discord` (TPCR-DISCORD-ICON-2026-11-20; forwards to the invite and carries og:image, so X shows a card instead of the grey placeholder a bare discord.gg link gets); swapping between the two is a Mini config change; the committed config stays all-null.

What: Fred, Nov 18 2026: the Discord line is its own text-only post, threaded as a reply under the 8:30 AM OBSERVED post, for a 14-day run.
The reply text is exactly `Free daily forecasts live on our Discord: <invite_url>` (`tweet_copy.DISCORD_CTA`; a URL weighs 23). The OBSERVED
and FORECAST texts are unchanged, byte-identical to before, whether the feature is off or on.

Gates (both required, else nothing is posted):
- env `TPCR_DISCORD_CTA_REPLY` equals `1` (unset or anything else = off).
- `config/tweet_format.json` `discord_cta` = `{"invite_url", "first_post_date", "last_post_date"}` (all null in the repo). `invite_url` must be exactly
  `https://discord.gg/<code>` (code `[A-Za-z0-9-]{2,32}`) or `https://hazeydata.ai/theme-park-crowd-report/discord` (https only, no query, fragment, trailing slash or newline) and comes only from config. Dates are America/Toronto posting dates (the day the reply goes out, not
  park day D), inclusive, `last = first + 13` (14 posts max). All null = off; partial or invalid = off plus one `ERROR tweet_format:` line on stderr.
- Placeholder invites are skipped with a logged reason even when the flag is on: null/missing, a code starting with `INVITE` (any case, e.g.
  `https://discord.gg/INVITE-X-DAILY`), containing `placeholder`, `example` or `xxx`, or equal to `x-daily`.
- A posting date outside the window is skipped with a logged reason.

The decision is one pure never-raising function, `tweet_format.discord_cta_reply(today, environ, cta) -> (text|None, reason)`; reasons: `off: TPCR_DISCORD_CTA_REPLY not 1`,
`skipped: invite missing`, `skipped: placeholder invite ...`, `skipped: outside window ...`, `skipped: config invalid ...`, `on`.

Flow (`wti_observed_tweet.post_discord_cta_reply`, new-format path only): after the OBSERVED post has a real id, and after `save_state`,
`tweet_format.record` and the success Discord line, it logs `discord_cta_reply ref=<D>: <reason>` and, only when on, calls `post_tweet(text, reply_to=<OBSERVED id>)`
once (no media, no retry), records `tweet_state.json["discord_cta_reply"][D] = {tweet_id, in_reply_to, posted_at}` (pruned after 14 days like `observed`)
and sends one Discord success line. No reply when OBSERVED failed, was id-missing, silent, already posted, a dry run, or old format.

Failure isolation: any exception or failure (API error, no id, `ID_MISSING`, requests exception, state write error, Discord alert error) is logged as
`ERROR discord_cta_reply ref=<D>: <type>: <short message>` on stderr plus a best-effort Discord warning, and is swallowed: no raise, no exit, no retry,
the OBSERVED post and its state are untouched and the exit status is what it would be without the feature.

Dry run: no X call. Stdout prints `DRY RUN discord_cta_reply: would_post=<bool> reason=<...>`, the text, `in_reply_to=<id of the OBSERVED post, assigned when it posts>` and
`thread: forecast <reply_to> -> OBSERVED -> Discord reply`; `dry_run.json` gains `discord_cta_reply` = `{would_post, reason, text, in_reply_to, observed_reply_to_tweet_id}`
(`would_post` is false when the OBSERVED itself would not post). The window check uses the America/Toronto date at run time (`cta_today = tweet_v2.now()`),
so a `--dry-run` for a past `--date` still checks today's date. The dry run cannot know the OBSERVED id, so `in_reply_to` shows the placeholder
`'<id of the OBSERVED post, assigned when it posts>'`; the demo script shows the real threading.

Offline demo (no network; installs the dry-run HTTP block, fake `post_tweet`, state in a temp dir):
`python3 operations/scripts/discord_cta_reply_demo.py --observed-id 111 --invite-url https://discord.gg/AbCdEf12 --today 2026-11-20 --flag 1`
prints JSON `{flag, invite_url, reason, text, in_reply_to, calls}`; `calls[0].reply.in_reply_to_tweet_id` is the OBSERVED id.

## Tests
`python3 -m unittest -v tests.test_tweet_v2 tests.test_tweet_guard tests.test_scorecard tests.test_tweet_format tests.test_tweet_v2_samples tests.test_tweet_v2_observed_option_a tests.test_tweet_v2_fonts tests.test_tweet_discord_cta`
(stubs `requests_oauthlib`; no network; use a python with pandas + pyarrow or the sample tests skip).
- `test_tweet_format`: the transition window, boundaries (incl. an original posted exactly at 16:00:00), tagged/untagged originals, naive clock, corrupt store, missing/corrupt config, custom `store_name`, a lookup failure inside and after the window, bad config skipping the 4 PM original (local alert, alert-file write failure logged with exit 0, no token needed, state-only unblock, observed/reply tags don't unblock, fixed config resumes the next run), old-video alt text with missing labels, old/new reply through the scripts, `post_discord` raising on non-2xx without leaking the token or body, and alerts whose delivery fails leaving the post, skip and exit code unchanged.
- `test_tweet_discord_cta`: OBSERVED/FORECAST text byte-identical to origin/main (flag off and on); both gates, placeholder kinds, window edges (Toronto), config validation; `wti_observed_tweet.main` end to end with mocks: exactly one reply threaded under the OBSERVED id, no reply on skip or OBSERVED failure, reply failures isolated (OBSERVED posted once, exit status unchanged), dry-run manifest, and the demo script.
- `test_tweet_v2_samples`: dry-renders every tpcr-meta#12 sample (forecast Sep 2-6, reply C Sep 2-6) from the same real data
  (`tests/fixtures/tweet_v2_samples/`) and compares: replies (Option A layout) keep each sample's kicker, headline after Fred's Oct 28 on-target ruling, observed, forecast and gap per park, and alt-text values; forecasts identical after Fred's three Oct 26 edits.
- `test_tweet_v2_fonts`: bundle hashes, TTF family names and OFL texts; a tampered bundle refuses; the card's data URIs are the bundled bytes; with Playwright Chromium and a fonts.conf that hides installed copies, the cards resolve to the bundled fonts (CDP `CSS.getPlatformFontsForNode`) and fall back without them (negative control), and the probe passes / flags both families; `build_day.sh` with a stub Chrome fails closed on a red probe (no PNG). Chromium tests skip without playwright.
- The three older suites run with the window moved to the past (`setUpModule`), so they test the new-format path.


## TPCR-JAN-03: text-only fallback and skip alerts

- Card failure: `cards.py` writes `R-<D>.meta.json` before it draws the reply card, so a refusal inside the draw
  (for example `gap -20.7 exceeds the fixed ±20 scale`) still leaves the reply facts. The ±20 card rule is unchanged.
- If the build fails or produces no MP4, and that meta file exists, the job builds the text with the same
  `tweet_copy` functions as a normal post and posts it with no media. The observed job replies to the same forecast
  tweet. State is saved as for a normal post, so a rerun does not post twice and the next reply can find the id.
  The log line is `TEXT_ONLY kind=<kind> ref=<D>: ...`. A text-only post also writes an alert saying the card failed.
- If the meta is missing, the text does not fit, or the observed reply has no forecast tweet, nothing is posted and
  the skip alerts. A failed MP4 upload still posts nothing (alt text stays required) and alerts.
- Alert channel: both jobs send skipped and failed posts through one function, `tweet_v2.raise_alert`. It prints `ALERT: ...` and
  appends one line to the local file `tweet_alerts.log`, next to `tweet_state.json`
  (`~/hazeydata/reports/wti_daily/tweet_alerts.log` on the Mini), or to `TPCR_TWEET_ALERT_FILE` if set. If writing the
  file fails, the printed alert remains and stderr records the write error. These alerts do not go to Discord: the Mini
  predicted log shows `ERROR: Discord alert failed (HTTPError)` on runs since at least Dec 21, 2026. Alerts never post to X.
- Dry run (`--dry-run` or `TPCR_TWEET_DRY_RUN=1`): alerts are printed as `DRY RUN alert (not sent): ...` and no alert file is written.
  The manifest adds `text_only`.
- The following outcomes call this function in each job where they apply: `skipped_no_data` (including the first day),
  `skipped_stale`, `skipped_bad_config`, `skipped_all_closed`, a closure-file error, a card failure with no usable text,
  no forecast tweet to reply to, a failed upload, and a failed tweet, including old-format observed replies.
  Also covered: a run blocked by the tweet guard, missing X credentials, and the forecast job's `skipped_before_cutover`.
  An unexpected exception escaping either job's `main()` records the exception type through the same function and is
  re-raised; the alert says to check the log and tweet state before rerunning, because X may already have accepted a post.
- Failed forecast post: if X rejects a normal forecast post (a non-2xx response), the forecast job writes
  `WTI predicted tweet skipped ref=<D>: Twitter API error, tweet failed; nothing posted` to the local alert file,
  saves no posted state, and exits 1. If X rejects a text-only fallback, a second local alert records that failure;
  the fallback's first alert, written before calling X, says it is attempting a text-only post.
- A rerun for a day already posted is a duplicate-prevention exit and does not alert. Invalid command-line arguments exit
  through argparse before the job starts.
- Discord remains only for notifications after X has accepted the original post: success notices, warnings when a normal
  post was accepted without an id, and notices for the optional Discord CTA reply.
- No reader of `tweet_alerts.log` exists yet, so writing this file does not notify a person.
  Owner: chief; choosing a delivery channel needs Fred.
