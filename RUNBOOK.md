# Runbook

Operator manual for deploying and running Personal Client Finder on GitHub Actions. Follow the sections in order. **Never paste secrets into chat, issues, commits, workflow files, or logs.** Add them only under repository secrets.

## 1. Repository setup (one time)

1. Create a **private** GitHub repository and push this project to `main`.
2. Open **Settings → Actions → General → Workflow permissions**, select **Read and write permissions**, and save. The workflow requests `contents: write` for its automatic `GITHUB_TOKEN`, which is needed to push the `state` branch. Without write access, state pushes fail and the fallback artifact/alert path activates.
3. Open the **Actions** tab and enable workflows if prompted. Scheduled workflows run from the default branch.
4. The workflow `.github/workflows/finder.yml` triggers on:
   - schedule: `17 * * * *` (UTC, hourly; minute 17 avoids the top-of-hour queue)
   - `workflow_dispatch` with mode `DRY_RUN`, `SEED`, or `LIVE` (default `DRY_RUN`)
5. The first run creates an orphan `state` branch through an ignored `.state/` worktree. Never merge `state` into `main`.

Before LIVE, edit these files and push:

- `profile.yaml`: replace the placeholder identity with your own true name, email, location, timezone, skills, languages, and links. Add verified facts with stable ids (`F1`, `F2`, ...), type, text, and any numbers they contain. Facts are the only evidence a draft may cite. LIVE and drafting refuse an empty facts list.
- `config.yaml`: replace the placeholder `contact_url` and `user_agent` (`https://github.com/your-handle/client-finder`) with your real HTTPS contact/repository URL. `user_agent` must contain `contact_url`. Set `timezone` (IANA name) and `metrics.digest_hour` (0–23 local hour). Leave `email.enabled: false` until SMTP is ready.
- Do not put any credential in either YAML file.

## 2. Secrets and variables

Configure under **Settings → Secrets and variables → Actions**.

### Secrets

| Secret | Needed for | Notes |
|---|---|---|
| `TOKEN_HARBOR_API_KEY` | Scoring and drafting (primary) | Key from tokenharbor.ai → Dashboard → API keys (starts with `thk_live_`). Uses the configured free models `deepseek-v4.1-flash:free` → `mimo-v2.6-flash:free`, which draw on TokenHarbor's free allowance and are not billed per token. Without it (and without the Groq fallback key), kept jobs are queued in state and an alert fires; no draft is invented. |
| `GROQ_API_KEY` | Optional LLM fallback | Free key from Groq Console. Used automatically only when `TOKEN_HARBOR_API_KEY` is empty and this key is set; the app then switches to Groq `openai/gpt-oss-120b` → `openai/gpt-oss-20b`. Not needed if `TOKEN_HARBOR_API_KEY` is present. |
| `TELEGRAM_BOT_TOKEN` | LIVE cards, approvals, digest, alerts | Token from @BotFather. Rotate immediately if leaked. |
| `TELEGRAM_CHAT_ID` | LIVE | Your numeric private-chat/user id. The bot only accepts updates where both sender id and chat id equal this value, so message the bot in a **private chat** (not a group) and start it with `/start`. Missing names are listed by config; a non-numeric value fails validation. |
| `SMTP_USER` | Optional email | Your SMTP login (for Gmail, your Gmail address). Requires `email.enabled: true`. |
| `SMTP_APP_PASSWORD` | Optional email | Gmail app password (requires 2-Step Verification). Requires `email.enabled: true`. |
| `HEALTHCHECK_PING_URL` | Optional external liveness monitor | Pinged after each successful run. May contain a monitor token, so keep it as a secret. |

If `email.enabled: true` and either SMTP secret is missing, config fails and names the missing variables only. If LIVE is missing Telegram secrets, it fails the same way. Fix the named secrets and rerun.

### Repository variable

| Variable | Values | Effect |
|---|---|---|
| `FINDER_MODE` | `DRY_RUN` (default if unset), `SEED`, `LIVE` | Mode used by scheduled runs. A manual **Run workflow** mode overrides it. Set it to `LIVE` only after the SEED and DRY_RUN checks below pass. |

Missing secrets appear as empty environment variables in Actions; the code treats an empty `TELEGRAM_CHAT_ID` as unset so DRY_RUN/SEED work before Telegram is configured. LIVE still rejects it by name.

## 3. First-run sequence: SEED → DRY_RUN → LIVE

1. **SEED** — Actions → **Client Finder** → **Run workflow** → branch `main` → mode `SEED` → **Run workflow**.
   - Expected: green run; no Telegram cards or messages; no LLM calls; `state.json` and `runs.jsonl` appear on the `state` branch; current feed jobs are marked seen.
   - LLM keys and Telegram secrets are not needed for SEED. Keep `email.enabled: false` until SMTP secrets exist.
   - This prevents the first LIVE run from flooding you with every job currently in the feeds.
2. **DRY_RUN** — Run workflow → mode `DRY_RUN`.
   - Expected: logs show a line such as `DRY_RUN: fetched=... deduped=... kept=... cards=... queued=...`; validated fixture-style cards print to the job log; `runs.jsonl` gets a line. Nothing goes to Telegram and no pending records are created.
   - Check scoring, draft quality, validator warnings, and source health. Tune `profile.yaml` facts or `config.yaml` keywords/thresholds as needed.
   - DRY_RUN marks processed jobs seen, just like LIVE. Jobs already processed in DRY_RUN will not become cards later; new jobs will. Use `/draft` after LIVE is enabled if you want an immediate test card.
3. **LIVE** — Make sure the profile has real facts, the contact URL is real, and Telegram secrets are set. Then go to **Settings → Secrets and variables → Actions → Variables** and add `FINDER_MODE` = `LIVE`.
   - For an immediate check, use **Run workflow → mode LIVE** (manual mode overrides the variable). Otherwise wait for the next hourly schedule.
   - Expected: cards (at most `max_drafts_per_run`) arrive in your private Telegram chat with Approve / Reject / Regenerate buttons. `state.json` on the `state` branch shows `pending` entries and an advancing `tg_offset`.
   - To test email, set `email.enabled: true` (with SMTP secrets), push, then approve a card whose displayed recipient is a safe address. Otherwise approvals return a copy-ready proposal in Telegram.

Scheduled runs stay `DRY_RUN` until `FINDER_MODE` is set to `LIVE`.

## 4. Daily operation and Telegram commands

Send commands to your bot in the same private chat. Unauthorized senders/chats are ignored.

| Command / button | Behavior |
|---|---|
| `/status` | Mode, paused flag, pending count and oldest age, seen count, today's counters, tokens used, and per-source health. |
| `/pause` | Sets the paused flag in state. Automatic fetching, queue draining, scoring, and drafting stop. Telegram polling, approvals, commands, digest/alerts, and manual `/draft` still work. |
| `/resume` | Clears the paused flag; automatic processing resumes on the next run. |
| `/draft <text>` | One-message manual job. Paste the full job description and URL (URL alone is rejected; the project never fetches login-walled pages). It enters the same score/draft/validate path, and a card is sent only if it passes the threshold and validation. Re-pasting the same job (same URL, or the same full text if no URL) is skipped as already processed. |
| `/draft` then next message | Same as above, two-step; send `/cancel` instead of a paste to abort. |
| `/start`, `/help` | Lists commands and reminds you that Upwork is manual-only. |
| **Approve** | Pops the pending record, saves an approved handled marker and an `approval_outbox` entry, then attempts email if `email.enabled` and the card shows a safe recipient (`SMTP_USER`); otherwise, or on SMTP failure/`NEEDS_EDIT`, sends a copy-ready proposal in Telegram. A second tap answers "Already handled." If the process dies before delivery, the next LIVE run drains the outbox; an interrupted SMTP attempt is never retried and falls back to copy-ready with a note. |
| **Reject** | Pops the pending record, marks it rejected, records the decision. |
| **Regenerate** | Generates and validates a fresh draft for the same pending job; keeps the existing card if regeneration fails. |

**Upwork is manual-only.** Never automate, scrape, or log into Upwork. Copy the job text (and URL) from your own browser, then send `/draft` and paste it. Manual drafts still work while paused and when the per-run automatic draft cap is reached.

Pending cards expire after `pending_ttl_hours` (72h). Telegram keeps undelivered updates for at most 24h, so taps during a longer Telegram outage or workflow disable may be lost; the digest and `/status` show pending age.

Pausing with `/pause` keeps the workflow alive for approvals and alerts. Disabling the workflow in the Actions tab stops everything and is not detected by the app itself; use an external heartbeat (below) if you need to notice that.

## 5. Digest, alerts, budgets, and heartbeat

- **Daily digest**: sent on the first run at or after `metrics.digest_hour` in the configured `timezone`, once per local day. It includes the funnel, decisions, runs, tokens/limit, 429s, estimated Actions minutes MTD, pending age, queue length, validator/approval rates, source health, this run's summary, and recent errors. It also acts as the daily heartbeat.
- **Alerts** (Telegram, at most once per condition per 24h; failed sends retry on a later run):
  - source failing 3 consecutive runs, or source healthy but empty for 3 runs
  - daily tokens at or above 80% of the limit
  - estimated Actions minutes at or above 80% of the monthly budget
  - validator failure rate above 30% (after at least 5 validations)
  - approval rate below 15% over the last 30 decisions
  - no digest for more than 48h
  - LLM unavailable/exhausted, or a configured model returned 404
  - state recovered from corruption/backup
- **External heartbeat**: the stale-digest alert only runs when the workflow runs. A disabled or never-firing workflow cannot report itself. Configure an external dead-man monitor (for example, a healthchecks.io-style check) and add its ping URL as the `HEALTHCHECK_PING_URL` secret. The workflow pings it only after a successful run; alert yourself if pings stop. Separately confirm the daily digest arrives in Telegram.
- **LLM limits**: The primary provider is TokenHarbor (`https://tokenharbor.ai/v1`, OpenAI-compatible): `deepseek-v4.1-flash:free` then `mimo-v2.6-flash:free`. These free models use TokenHarbor's free allowance and are never billed; free accounts are limited to 60 requests/minute and 1,800 requests/hour (shared across keys and models). If TokenHarbor rate-limits or the free allowance runs out, the model chain is tried and remaining jobs queue in state for a later run. The app's own `daily_token_limit` (200K) and `per_run_token_ceiling` still apply; drafting stops at 80% of the daily token budget. When `TOKEN_HARBOR_API_KEY` is empty and `GROQ_API_KEY` is set, the Groq fallback (gpt-oss, roughly 30 RPM, 1K RPD, 8K TPM, 200K TPD) is used instead. The per-run ceiling and 85s run deadline keep a run bounded.
- **Actions limits**: private repositories on GitHub Free are budgeted at 2,000 Actions minutes/month, with each job rounded up per minute. Check **Settings → Billing** periodically. The digest's Actions number estimates app runtime (rounded up per run) and excludes checkout/setup/install overhead, so billing will be higher. Hourly jobs are about 720 jobs/month before rounding overhead. If approaching the limit, reduce the schedule frequency or disable the workflow.
- Scheduled runs can be delayed or dropped by GitHub under load. Source intervals and backoff are driven from state, not from an assumed fixed clock.
- Workflow job timeout is 8 minutes; the app stops starting new jobs at `max_run_seconds` (85s) so it can persist state before the job ends.

## 6. State storage, corruption, and push-failure recovery

The `state` branch stores only runtime files: `state.json`, `state.backup.json`, `runs.jsonl`, and any `state.json.corrupt-<UTC>` files. The `.state/` worktree is gitignored and never committed to `main`.

- Writes are atomic (same-directory temp file + replace). Before each save, the previous valid file is copied to `state.backup.json`.
- Crash recovery: approvals are queued in `approval_outbox` until delivery succeeds (drained at the start of every LIVE run); queued LLM jobs are removed only after processing, and an already-carded job is skipped. Card sends persist `sending` and mark the job seen before `sendMessage`, so a kill mid-send never re-sends the card and its Approve/Reject buttons still work.
- Each run commits state and pushes `HEAD:refs/heads/state` with `git fetch` + `git rebase` and up to 3 attempts. The push step uses `if: always()` so state is saved even when the finder step fails.
- **Corrupt state**: the bad file is renamed to `state.json.corrupt-<timestamp>`, `state.backup.json` is restored, and a `state_recovered` alert fires. If no valid backup exists, defaults are used and the alert says so. After a "defaults used" recovery, run SEED before returning to LIVE to avoid a possible first-run flood.
- **Push failure**: the job stays failed, state files are uploaded as artifact `state-fallback-<run_id>-<run_attempt>` (kept 14 days, listed on the run summary page), and a Telegram alert is sent if Telegram secrets exist. The artifact contains only state files, never secrets. Restore it promptly, before approving cards or running LIVE again, because pending/handled records from that run exist only in the artifact until restored.

### Restoring a fallback artifact

1. Download the artifact from the failed run page (or `gh run download <run_id> --name state-fallback-<run_id>-<run_attempt> --dir fallback`). Confirm it contains `state.json`, `state.backup.json`, and `runs.jsonl`.
2. Check out the state branch locally, copy the files in, commit, and push:

   ```bash
   git clone --branch state --single-branch git@github.com:<owner>/<repo>.git finder-state
   cd finder-state
   cp ../fallback/state.json ../fallback/state.backup.json ../fallback/runs.jsonl .
   git add state.json state.backup.json runs.jsonl
   git commit -m "restore state from fallback artifact"
   git push origin state
   ```

3. If the push is rejected because the remote `state` branch advanced, `git pull --rebase origin state` and resolve conflicts. Do not force-push. If later successful runs already pushed newer state, compare `last_run_at` and pending entries before restoring so you do not overwrite newer state with an older artifact.
4. The next workflow run loads the restored state. If restoration is impossible, delete/replace the `state` branch contents and run SEED before LIVE; this loses seen history, pending approvals, and handled records.

## 7. Key rotation and incident response

Rotate at the provider first, then update the GitHub secret. Never print the value.

- **TokenHarbor API key**: in tokenharbor.ai → Dashboard → API keys, revoke or replace the key, update the `TOKEN_HARBOR_API_KEY` secret, verify a DRY_RUN or LIVE run succeeds, then revoke the old key if not already revoked. Confirm the account email is verified; unverified keys return `403 email_verification_required`.
- **Groq API key (fallback only)**: create a new key in Groq Console, update the `GROQ_API_KEY` secret, verify a DRY_RUN or LIVE run succeeds, then revoke the old key. If you no longer use the fallback, delete the secret instead.
- **Telegram bot token**: send `/revoke` to @BotFather (or revoke via BotFather), update `TELEGRAM_BOT_TOKEN`, and manually run a DRY_RUN config check and a LIVE run. If you switch to a new bot, start a private chat with it and update `TELEGRAM_CHAT_ID` if your numeric id changed.
- **SMTP app password**: revoke the old app password in your Google Account and create a new one; update `SMTP_APP_PASSWORD`. An SMTP auth failure at approval falls back to copy-ready and records the error.
- **`HEALTHCHECK_PING_URL`**: regenerate the check URL/ping key at your monitor, update the secret, and confirm the next successful run pings it.
- **GitHub token**: `GITHUB_TOKEN` is issued automatically per job; do not create or store a PAT in this repository. If the repository or a maintainer account is compromised, rotate all provider secrets above, review recent workflow runs/artifacts, and delete the `state` branch if its contents may be tainted.
- **Leak checklist**: revoke the leaked credential, update the secret, delete any leaked logs/artifacts, review Actions run history, and rotate any other secrets that appeared alongside it. `state.json` contains job drafts/approval data but no configured secrets.

## 8. Troubleshooting

| Symptom | Check / action |
|---|---|
| Config error naming variables | Add the named repository secrets; values are never printed. LIVE requires `TELEGRAM_BOT_TOKEN` and a numeric `TELEGRAM_CHAT_ID`; email requires both SMTP secrets. |
| `LIVE requires verified facts in profile.yaml` | Fill `profile.yaml` with true facts and identity before LIVE. |
| Run fails on state push | Confirm workflow permissions are read/write and the repo is private; restore the fallback artifact as above. |
| No cards | Check `/status` for pause, pending, source health, and tokens; confirm `min_score`, daily budget, queue, and whether jobs were already consumed by SEED/DRY_RUN. Use `/draft` for a manual test. |
| No digest or alerts | Confirm workflow is enabled and not delayed, Telegram secrets are correct, and `timezone`/`digest_hour` are what you expect. Check the external heartbeat. |
| Source failing/empty alerts | Inspect the source URL/feed; a 403/429/HTML response causes backoff and degraded state. Reddit is disabled by default because Actions IPs commonly receive 403. |
| LLM unavailable / 429 / model 404 | Jobs are queued and alerted; no fake draft is created. Check `TOKEN_HARBOR_API_KEY` validity/email verification, TokenHarbor status and free-model IDs (`deepseek-v4.1-flash:free`, `mimo-v2.6-flash:free`), or the Groq fallback if it is active, then let the next run drain the queue. A `404` triggers a `model_missing:<model>` alert and tries the next model. |
| Button says "Not found; it may have expired" | Pending TTL (72h) passed, state was reset, or the pending record was never restored after a push failure. Telegram updates older than 24h may also be lost. |
| Email not sent | Check `email.enabled`, SMTP secrets, recipient blocklist/validation, and that the draft is not `NEEDS_EDIT`; copy-ready fallback is expected on failure. |

## 9. Scope and compliance reminders

- Upwork: **manual-only** via `/draft`. No scraping, browser automation, login automation, or unofficial APIs.
- Keep the honest `User-Agent` containing your real contact URL. Do not spoof it.
- Keep the repository private; cards contain job data and proposals, and artifacts/state may contain job contact details.
- RemoteOK and Remotive require linking back to the original listing and mentioning the source; cards keep the original URL and source label. Remotive is fetched at most every 6 hours (≤4 calls/day).
