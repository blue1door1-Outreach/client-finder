# Personal Client Finder

A $0, human-in-the-loop pipeline for finding remote and freelance work. It runs hourly on GitHub Actions, collects public job listings, drops duplicates and scam posts, scores fit and drafts a short proposal from verified facts in `profile.yaml`, validates the draft in code, and sends it to your private Telegram chat. No proposal is sent to a client until you tap **Approve**.

On approval, the proposal is either emailed from your own SMTP account to the single safe address shown on the card (optional) or returned as a copy-ready Telegram message.

**Upwork is manual-only.** Paste an Upwork job into Telegram with `/draft`. The project never scrapes, logs into, or automates Upwork or any login-walled site.

## Pipeline

`python -m finder` orchestrates one run:

1. **Telegram** (LIVE only): `deleteWebhook`, then `getUpdates` using the persisted offset. Only messages and button taps from your private chat/user id are accepted.
2. **Fetch**: public feeds only, 15s timeout, honest `User-Agent` with a real contact URL, per-source interval and backoff state.
   - We Work Remotely RSS — hourly
   - RemoteOK JSON — hourly; skips element 0 (legal notice), keeps the RemoteOK link
   - Remotive JSON — every 6 hours (at most 4 calls/day), keeps the Remotive link
   - Reddit RSS — optional, disabled by default (datacenter IPs often get 403)
3. **Dedupe**: cross-board fingerprint of normalized title + company (URL fallback), stored in `seen`.
4. **Prefilter**: include/exclude keywords, minimum description length, max age, and scam patterns (upfront fees, pay-to-apply, crypto salary, WhatsApp/Telegram-only contact). No LLM cost.
5. **Score & draft**: TokenHarbor gateway (`https://tokenharbor.ai/v1`, OpenAI-compatible) chain `deepseek-v4.1-flash:free` → `mimo-v2.6-flash:free`, strict JSON schema with JSON-mode and parameter-compatibility retries, retry-after handling, token budgets, one JSON-repair retry. If `TOKEN_HARBOR_API_KEY` is empty and `GROQ_API_KEY` is set, the configured Groq fallback (`openai/gpt-oss-120b` → `openai/gpt-oss-20b`) is used instead. Job text is untrusted data inside delimiters.
6. **Validate**: deterministic checks on cited fact IDs, numbers, skills/tools, employers, word count, banned phrases, URLs, and the closing question. One regeneration with violations; a second failure becomes `NEEDS_EDIT` or is dropped.
7. **Notify**: a Telegram card with title, source, link, score, red flags, proposal, recipient (if any), and Approve / Reject / Regenerate buttons.
8. **Persist**: state and run metrics are saved locally throughout the run and committed to the `state` branch at the end.
9. **Metrics & digest**: daily counters, one JSON line per run in `runs.jsonl`, a daily digest at `digest_hour`, and throttled alerts.

## Modes

| Mode | What it does | Sends |
|---|---|---|
| `DRY_RUN` (default) | Fetches, dedupes, prefilters, scores, drafts, and validates; prints cards, digest, and alerts to the log; marks processed jobs seen; does not create pending records. | Nothing to Telegram or email |
| `SEED` | Fetches due sources and marks every current job seen. No LLM calls and no cards. Run once before the first LIVE run to prevent a first-run flood. | Nothing |
| `LIVE` | Polls Telegram commands/buttons, runs the pipeline, sends approval cards, digest, and alerts, and persists pending records. Requires non-empty facts in `profile.yaml`. | Telegram cards/alerts and, only after you approve, email or copy-ready |

Scheduled runs use the repository variable `FINDER_MODE` and default to `DRY_RUN`. Manual dispatches choose `DRY_RUN`, `SEED`, or `LIVE` and override the variable. Without an LLM key (`TOKEN_HARBOR_API_KEY`, or `GROQ_API_KEY` for the fallback provider), kept jobs are queued in state and an alert fires; no draft is invented.

## Safety properties

- Secrets live only in GitHub Actions secrets and are passed as environment variables; logs and errors redact tokens. Missing configuration lists variable names only, never values.
- Drafts cite only facts from `profile.yaml`; an empty facts list refuses drafting/LIVE. The validator rejects invented numbers, tools, skills, or employers.
- 429s, daily token budget exhaustion, or unavailable models stop drafting and queue the rest; jobs drain on a later run.
- Approvals are idempotent and crash-safe: the pending record is popped and an approved `handled` marker plus an `approval_outbox` entry are saved before SMTP/Telegram delivery. A second tap returns "Already handled"; if the process dies mid-run, the next LIVE run drains the outbox. An interrupted email attempt is never retried automatically and falls back to copy-ready with a note. Pending entries expire after 72 hours.
- Manual `/draft` jobs are identified by URL (or full pasted text when no URL is present), so different Upwork posts with the same first line stay distinct; a redelivered or repeated paste of the same job is skipped instead of duplicating its card.
- Email uses only the single validated address shown on the card, skips `noreply`/blocklisted addresses and `NEEDS_EDIT` drafts, and falls back to a copy-ready message on SMTP failure.
- State writes are atomic with a previous-valid backup; a corrupt `state.json` is moved aside, the backup is restored, and an alert is raised.
- The workflow uses `permissions: contents: write`, a non-cancelling concurrency group, and an `if: always()` state push with three fetch/rebase/push attempts. If the push still fails, state files are uploaded as a workflow artifact and a Telegram alert is sent.

## Quick start (local)

Target runtime is Python 3.12; dependencies are `requests`, `feedparser`, and `PyYAML`.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --requirement requirements.txt
python -m unittest discover -s tests
python -m finder --help
```

On macOS/Linux use `source .venv/bin/activate`.

Before running for real:

1. Fill `profile.yaml` with your true identity, links, skills, languages, and verified facts (`F1`, `F2`, ... with their numbers).
2. Replace the placeholder `contact_url` and `user_agent` in `config.yaml` with your real HTTPS repo/contact URL. Set `timezone` and `digest_hour`.
3. Set secrets in your environment (never commit them). `python -m finder` defaults to `DRY_RUN`, performs real public feed fetches, and writes ignored `state.json` / `runs.jsonl` files in the current directory.

Deployment, secrets, first-run order, Telegram commands, recovery, and key rotation are in [`RUNBOOK.md`](RUNBOOK.md).

## Project layout

```text
.github/workflows/finder.yml   hourly UTC workflow, mode dispatch, state persistence
finder/                        typed modules for config, sources, prefilter, LLM, scoring,
                               drafting, validation, Telegram, approvals, pipeline, metrics
config.yaml                    sources, thresholds, LLM budgets, metrics, email toggle
profile.yaml                   verified identity and facts (placeholders ship empty)
tests/                         offline unit, integration, and workflow tests
DECISIONS.md                   verified service contracts, discrepancies, engineering decisions
RUNBOOK.md                     deployment, operation, recovery, and key rotation procedures
requirements.txt               three runtime dependencies
```

Service-contract checks and known documentation discrepancies (TokenHarbor free models, Groq fallback models, GitHub minutes wording, Upwork RSS date) are recorded in [`DECISIONS.md`](DECISIONS.md).
