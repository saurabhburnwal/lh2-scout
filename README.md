# LH2 Scout

**Which data partnerships are worth pursuing with this company, why, and what should we ask for each one?**

LH2 Scout takes company names from Google Sheets, researches public workflows and recommends specific datasets for AI training or evaluation. **One structured Gemini response covers up to three distinct opportunities.** The Sheet shows one primary recommendation. The dashboard keeps every opportunity, its evidence and the question that could change the decision.

**Upgrade status.** [Bounded recovery](#recovery-and-limits) requires a separate owner-approved database migration. Until then, existing installations keep the single-attempt limit. The hosted examples below predate this change.

**[Open LH2 Scout](https://p01--lh2-scout--bptpx2drc5zq.code.run/)** · [Compare two live PostHog opportunities](https://p01--lh2-scout--bptpx2drc5zq.code.run/?company=72fd1807-db27-432d-9682-0cba26e2807a)

**[Latest build and test results](https://github.com/saurabhburnwal/lh2-scout/actions/workflows/ci.yml)** · **[Research runs](https://github.com/saurabhburnwal/lh2-scout/actions/workflows/pipeline.yml)** The [verification notes](#verification-results) distinguish the controlled browser suite from live integration results. Reviewers receive access details privately. Check Run history for confirmed scheduled work.

## Try it as a reviewer

1. Choose **Open Sheet**, enter the privately supplied reviewer code and continue to Google Sheets. Access to the link requires the sharing permissions granted by the Sheet owner. Use only public company information.
2. Add a company in column A of the **Companies** tab. An official website in B helps distinguish similar names. Country in C is optional. Start at row 2 and leave the generated columns untouched.
3. Wait for a scheduled scan or choose **Run now** and enter the reviewer code. Follow the returned run ID in **Run history**. The worker checks the whole Sheet, including pending writes.
4. Open the assessment URL in column L or select the company in the dashboard. Compare fit and confidence, expand a dataset, then select a citation to inspect the exact passage, publisher, retrieval time and collection method. **Back to citation** returns to the claim. **Copy question** copies the follow-up for that dataset.
5. Leave the inputs unchanged for the next run. A completed, synced row should be skipped with zero new generation requests.

A scan can finish with failed rows. Check **Failed** alongside **Synced**. A synced row can explain a technical failure.

## How Scout judges a partnership

**Fit** measures whether LH2 should pursue a conversation about specific records for a specific AI task. A documented capability alone cannot establish ownership or permission to reuse data.

| Fit | Decision rule |
| --- | --- |
| Prioritize | Concrete records and a useful AI task justify outreach. |
| Investigate | A consequential gap remains in control, feasibility or linkage to outcomes. |
| Deprioritize | Evidence shows a restriction or poor fit for these records. |
| Insufficient evidence | Discovery found too few useful observations, or the model returned a supported abstention. Show low confidence, no primary dataset and a follow-up. |

**Confidence** is assessed independently for each recommendation. One original publisher caps it at Medium. Indirect clues alone cap it at Low. High requires independent corroboration of decisive facts. Repeated passages count once. A material unresolved conflict blocks High and Prioritize. Local checks retain original values and explain adjustments.

### Evidence coverage

Expand **Evidence coverage** on a dataset to see what the cited passages establish, which restrictions apply and what to ask next. Click a citation to read its source. A dataset can have well-documented restrictions and still be a poor fit.

The [coverage rules](scout/scorecard.py) assign 25 points to ownership and licensing, 20 to proprietary records, 15 to AI task relevance and 10 each to scale, quality, access and partnership readiness. A supported finding or explicit restriction earns full weight, partial evidence earns half and unknowns earn zero. These weights are a review aid. They do not establish permission, change the ranking or predict the probability of a deal. The rules can miss paraphrases. Zero means no matching evidence was recognized in the cited observations.

New assessments save their breakdown with the decision. For older assessments the API computes it from the saved citations on read, leaving the original decision and database untouched.

### One company, three decisions

This [fictional example](tests/assessment_cases.py) is also used in the dashboard tests. The provider returns the video opportunity first. The production ranker puts the synthetic workflow first, while keeping the restriction scoped to customer videos.

| Dataset | Fit · confidence | What would change the decision? |
| --- | --- | --- |
| Synthetic action and screen histories | Prioritize · High | Can a set of linked actions and expected screens be licensed for external evaluation? |
| Tagged support tickets | Investigate · Medium | Are categories linked to verified resolutions? |
| Customer production videos | Deprioritize · Medium | Does a separate opt-in collection permit external training? |

The worker ranks Prioritize above Investigate above Deprioritize. Ties are resolved by confidence from High to Low, then alphabetically by normalized dataset and workflow. The worker records its selection in `primary_index`. The dashboard follows that index even if the selected candidate arrives later in the array. This selection supplies the Sheet's fit, confidence, dataset, rationale, evidence and follow-up. The count is **3**. All three decisions remain available through the detail API and dashboard. No candidate is added to reach a target count.

## Architecture

```mermaid
flowchart LR
    S[Google Sheets] -->|Inputs and row UUID| W[Python worker in GitHub Actions]
    G[Schedule] --> W
    U[React dashboard] --> A[FastAPI on Northflank]
    A -->|Protected workflow dispatch| W
    W --> C[Tavily links, public HTTP and Playwright]
    C -->|Numbered passages| P[(Neon Postgres)]
    P -->|Evidence and reservation| W
    W -->|Eligible attempt| J[Gemini]
    J -->|Confirmed transient failure and retry time| P
    J -->|One structured response| V[Local validation and ranking]
    V -->|All opportunities and pending sync| P
    P -->|Saved primary decision| W
    W -->|Authenticated RAW update| S
    P -->|Read-only projections| A
```

- **Collection.** [Discovery](scout/discovery/) checks identity and follows public links, including partner pages, documentation and restrictions. Tavily supplies leads with generated answers disabled. A browser click must reveal a relevant passage. Scout checks public addresses on redirects and browser requests, skips barriers and excludes snippets from evidence.
- **Generation.** A resolved company needs at least two distinct observations, including a Playwright passage. The [worker](scout/worker.py) uses Postgres session locks and a committed reservation per research key and attempt number. The key combines verified domain, country and rubric version. The [judge](scout/judge.py) sends all evidence together with implicit retries, fallback models and repair calls disabled.
- **Validation.** The response is saved privately before parsing. Strict validation rejects malformed structures, a fourth opportunity, duplicate candidates, invented evidence IDs and missing browser citations. Checks cover quotations, numbers and selected scope conflicts. A person should still compare every claim with its source, especially product limits, retention and rights.
- **Persistence.** [Postgres](scout/schema.sql) stores runs, row mappings, assessments, attempts, evidence, collection history, provider cooldowns and workbook snapshots. The ordered JSONB array and pending row mapping are durable before sync. The [Sheets client](scout/sheets.py) re-finds the UUID in hidden column N and compares the inputs before updating D–M as literal values. Concurrent edits between the final read and write remain a narrow race.
- **Delivery.** [FastAPI](scout/web.py) serves the [React and TypeScript workspace](frontend/src/) and reads from Postgres. TanStack Query refreshes the list and polls an active run. The worker runs independently of the web process, so a cold or unavailable dashboard does not prevent scheduled research and Sheet updates.

### How Scout selects and checks sources

Scout budgets 90 seconds, four searches and eight page visits per company, including at most two browser documents. After identity and product discovery, Scout uses a record type observed on the site to look for independent evidence and official terms covering ownership, retention or reuse. A licensing signal can trigger a more specific partnership query when search budget remains. Only terms from a controlled vocabulary can carry over from page text into these queries.

Scout prioritizes public guides and in-page disclosures over menus and account links. A click must reveal a new passage. If the document reloads during inspection, Scout reads the replacement before choosing a control. On a partner page covering several vendors, Scout only keeps passages that name the company being researched.

Scout ranks passages across the collected pages before choosing up to ten excerpts, with at most two per page. The selector favors concrete fields, linked outcomes, restrictions and independent observations. It preserves differences in numbers and negation. In a [frozen public-page replay](evaluation/README.md), the target passage appeared in the first two candidates on 15 of 20 development pages, up from 7, and on 4 of 8 held-out pages, up from 3. This measures per-page retrieval. The same evaluation guide describes how to measure decision accuracy separately with independent human labels.

One Gemini response covers all candidate datasets. The response schema lists the available evidence IDs and asks for a browser observation tied to one candidate or the abstention. Each opportunity must cite its own facts. A citation in the rationale cannot borrow another candidate's source, even when both datasets belong to the same company. Scout checks explicit claims about rights and retention against the cited passages. A question about permission can remain open. These text checks cannot establish permission to reuse data.

### Frontend and routing

The FastAPI template mounts React. Vite builds the assets in a separate Node stage. The final Python web image serves the compiled files and local Inter fonts from `/static/dist/`. The worker acquires no frontend dependencies. Use the browser URL to open or share a company or run history. The table retains the current search, filters and sort order while a native dialog is open.

The typed client calls only same-origin endpoints. TanStack Query polls active runs every five seconds, stops on a terminal status and refreshes the company list and open assessment. The list also checks for new scheduled activity every minute. A reviewer action sends the code from the password field once and clears it immediately. No credential is stored in the query cache or browser storage. API errors expose a retry for reads. A dispatch with an uncertain outcome needs a run history check before any new submission.

The API supplies categorical confidence, stage text and counters. The UI shows those values as returned. It has no estimate of percentage complete, next actual start time or data licensing rights. The history endpoint embedded in `GET /companies` covers the last 40 recorded workflow runs. A failure before the worker starts can require inspecting the Actions run directly.

## Reproduce the build and tests

Use Linux with Python 3.12, Node.js 24, npm, Docker and the PostgreSQL client. Install from the pinned Python requirements and npm lockfile. The isolated suite uses real Postgres and Chromium, with external provider and Sheets responses controlled at their boundaries.

```bash
git clone https://github.com/saurabhburnwal/lh2-scout.git
cd lh2-scout
git rev-parse HEAD
git status --short
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m playwright install --with-deps --only-shell chromium
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
python -m ruff check .
```

The frontend build type-checks the source and writes assets under `scout/static/dist/`. Build it before running browser tests. For local development, `npm --prefix frontend run dev` proxies the API to FastAPI on port 8000.

Start a disposable test database. The password below is the local fixture default. Keep this container bound to loopback.

```bash
docker run --detach --rm --name lh2-scout-test \
  --publish 127.0.0.1:54391:5432 \
  --env POSTGRES_DB=scout_test --env POSTGRES_PASSWORD=scout-test postgres:17-alpine
docker exec lh2-scout-test pg_isready -U postgres -d scout_test
```

When Postgres reports that it is accepting connections, run the suite and build both images.

```bash
python -m pytest -q -ra
docker build --target web -t lh2-scout-web .
docker build --target worker -t lh2-scout-worker .
docker stop lh2-scout-test
```

For an existing disposable database set `TEST_DATABASE_URL` to a database ending in `_test` with permission to create schemas. Each database case uses its own schema. The [dashboard tests](tests/test_dashboard.py) check that all opportunities reach the UI. The [recovery tests](tests/test_recovery.py) count outbound requests across duplicate rows and worker restarts.

## Connect the services

Use a dedicated database and spreadsheet. [The environment template](.env.example) contains names only. Inject configuration into the relevant process. Python reads the process environment directly. Keep private values outside version control and Docker build arguments.

| Owner | Names | Configuration |
| --- | --- | --- |
| GitHub Actions secrets · worker | `DATABASE_URL`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `GEMINI_API_KEY`, `TAVILY_API_KEY`, `SHEET_ID` | Direct Postgres URI for `scout_worker`, complete service-account JSON, free-tier provider keys and private workbook ID |
| GitHub Actions variables · worker | `GEMINI_MODEL`, `APP_BASE_URL` | Model ID verified with the key and the public HTTPS origin without a path |
| Northflank runtime secrets · web | `WEB_DATABASE_URL`, `DISPATCH_TOKEN`, `REVIEWER_CODE`, `SHEET_ID` | Read-only Postgres URI for `scout_web`, repository-scoped GitHub token, private reviewer code and the same spreadsheet ID |
| Northflank runtime settings · web | `SCOUT_REPOSITORY`, `SCOUT_REVISION`, `PORT` | `owner/repo`, full deployed commit SHA and `8000` |

Keep `SHEET_ID` in Actions secrets. An ordinary variable can appear in a public run log and would reveal the link to a workbook shared by link.

### 1. Create Postgres roles

Create a dedicated Neon Free database. Connect as its migration owner with `psql` using private connection settings, for example `PGHOST`, `PGDATABASE`, `PGUSER`, `PGSSLMODE=require` and a protected password file. Confirm the target before applying permissions. The script changes grants on the public schema.

```bash
psql -X -c 'SELECT current_database(), current_user'
psql -X -v ON_ERROR_STOP=1 -1 -f scout/schema.sql
psql -X -v ON_ERROR_STOP=1 -f sql/permissions.sql
psql -X -c '\password scout_worker'
psql -X -c '\password scout_web'
psql -X -v ON_ERROR_STOP=1 -f sql/verify.sql
```

The schema is repeatable. Alternatively, run `python -m scout.db` with an owner-only `DATABASE_URL` for migration. Use the restricted roles at runtime. The grant check should show that the web login can read safe evidence. It cannot read private payloads or Sheet IDs, and cannot write results. Neither runtime role can delete reservations. The worker requires a direct connection because its advisory locks span transactions.

#### Upgrade an existing installation

The web app and worker detect the installed schema without creating tables or changing grants. Before migration the API labels all saved assessments `unfiltered`, with unknown Sheet row counts. The dashboard keeps existing links available and identifies this scope. Each key still has one reservation. A partial installation stops the scan before Sheet access and returns a database error for the assessment list. Schema changes take an exclusive advisory lock shared by active workers.

After migration approval, pause new scans and let existing workers finish. Take a recoverable database backup. Apply the schema, permissions and verification SQL above as owner, preserving existing role passwords. Verify the private attempt counts and grants before enabling the new worker and web revision together. Never mix the old single-row writer with the multi-attempt schema. A rollback must preserve all attempt history and keep dispatch paused until the writer can read that history.

Until the first complete scan saves a workbook snapshot, the dashboard distinguishes an unknown membership from an empty Sheet. A migration grants no automatic legacy retries. See [targeted recovery](#recover-an-existing-provider-failure).

### 2. Initialize the Sheet and provider access

Enable the Google Sheets API, create a dedicated service account and share one blank, single-tab workbook with its email as Editor. Set `SHEET_ID` and `GOOGLE_SERVICE_ACCOUNT_JSON` in a private shell, then run once.

```bash
python -m scout.sheets
```

This creates the Companies header, protects generated fields and leaves A2:C editable. Give intended reviewers edit access separately. Choose a structured-output model available on the [Gemini free tier](https://ai.google.dev/gemini-api/docs/pricing). The live trial used `gemini-3.5-flash-lite`. Verify current access for your project. Keep paid usage disabled on both providers.

### 3. Configure Actions and Northflank

1. Use `main` as the default branch. Configure the worker secrets and variables above, leaving `APP_BASE_URL` for step 3. Create a fine-grained token limited to this repository with [Actions write permission](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event) for the web service.
2. In a [Northflank Developer Sandbox](https://northflank.com/docs/v1/application/getting-started/create-a-project), connect the repository and create a [combined service](https://northflank.com/docs/v1/application/getting-started/build-and-deploy-your-code) from `main`. Choose Dockerfile builds with context `/` and path `/Dockerfile`. The final default stage is `web`. Keep its default start command.
3. Set the [runtime variables](https://northflank.com/docs/v1/application/run/inject-runtime-variables) listed for the web process. Use one free instance. Expose internal port 8000 as [public HTTP](https://northflank.com/docs/v1/application/network/configure-ports) and configure an HTTP readiness check on `/health`. Deploy and copy the assigned HTTPS origin into the Actions variable `APP_BASE_URL`.
4. Enable Actions. Match the deployed build SHA to the tested commit. Check both endpoints below. Health reports the configured revision and process status. The company endpoint also exercises the database.
5. Add a fresh row and wait for a genuine scheduled run. Verify the UUID, ten output fields and detail link. Then request a manual run from the dashboard and compare its ID, counts and trigger with GitHub Actions.

```bash
curl --fail --silent --show-error "$APP_BASE_URL/health"
curl --fail --silent --show-error "$APP_BASE_URL/companies"
```

[Push CI](.github/workflows/ci.yml) runs lint, the frontend build, Postgres and browser tests, both Docker builds and a worker Chromium launch. [The pipeline](.github/workflows/pipeline.yml) handles both `workflow_dispatch` and `7-59/15 * * * *` UTC. One concurrency group serializes processing. The worker runs on the first attempt of a main-branch job. Request a fresh scan to process eligible pending work.

### External timer

The external timer submits a workflow dispatch to GitHub every 15 minutes. GitHub's native schedule remains available independently. All triggers share the production concurrency group and the same worker reservations. A scan can use search or generation credits if it finds eligible inputs.

1. Create a dedicated fine-grained GitHub token limited to this repository with Actions read and write access. Set an expiry and plan rotation. Keep it separate from the dashboard token and other projects.
2. Configure a private cron-job.org job to POST to `https://api.github.com/repos/OWNER/REPO/actions/workflows/pipeline.yml/dispatches`, replacing the repository path. Use the following body.

```json
{"ref":"main","inputs":{"source":"cron-job.org"}}
```

3. Set the Authorization header to Bearer followed by the token in the scheduler only. Set `Accept` to `application/vnd.github+json`, `Content-Type` to `application/json`, and `X-GitHub-Api-Version` to `2026-03-10`. Keep TLS verification on. Disable redirect following and response storage. Enable failure alerts. A successful dispatch returns HTTP 200 with a run ID. Verify completion separately in Actions and Scout.
4. Match the GitHub run titled **Scout · cron-job.org** to the worker ID in Run history. The **External timer** label comes from the declared source input. It is a routing label and grants no permissions. The worker stores these runs as `external_cron`. The API preserves `trigger=workflow_dispatch` with `source=cron-job.org`. Ordinary dispatches default to **Manual**. Only native GitHub schedule events update the scheduled-run indicators.
5. If the timer must be stopped, disable that job in cron-job.org before revoking its dedicated token. Dashboard dispatch and the native GitHub schedule remain separate.

### 4. Run locally against configured services

Export the web variables in one terminal and the worker variables in another. A worker invocation performs real research and can write to the configured Sheet. Its `APP_BASE_URL` must be an HTTPS origin even when the dashboard is running locally. Use a dedicated test workbook for integration trials.

```bash
python -m uvicorn scout.web:app --host 127.0.0.1 --port 8000 --no-access-log
```

```bash
python -m scout.worker
```

To run the same services in containers, use separate ignored `.env.web` and `.env.worker` files with one unquoted `NAME=value` per line. Compact the service-account JSON onto one line with escaped newlines in its key.

```bash
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env.web lh2-scout-web
docker run --rm --init --shm-size=1g --env-file .env.worker lh2-scout-worker
```

Local scans return a UUID. Query it through the run endpoint. Dashboard history lists GitHub schedule and dispatch events only.

## API

| Route | Result |
| --- | --- |
| `GET /` | Workspace with deep links at `/?company=<uuid>` and `/?view=runs` |
| `GET /health` | Process status and configured revision |
| `GET /companies` | Current companies, Sheet row count, latest triggers, last completed scan, last clean schedule and recent workflow history |
| `GET /companies/{uuid}` | Full ordered decisions, primary index, abstention, evidence and cumulative HTTP attempts in `model.requests` |
| `GET /runs/{id}` | Saved run or GitHub progress while the worker is starting |
| `POST /runs` | Reviewer code in a JSON `code` field. Returns HTTP 202 and a confirmed GitHub run ID on acceptance |
| `POST /sheet` | Same reviewer check. Returns the Sheet URL to the authorized caller |

Both protected routes share a per-process limit of 15 attempts per minute. Dispatch also has a 30-second cooldown. Public reads expose company research. Keep personal data and confidential company material out of the Sheet.

## Recovery and limits

One assessment cycle spans all scheduled and manual scans for a research key. A fresh success takes one HTTP attempt. **At most one attempt per scan and three over the key’s lifetime** are allowed. A restart, duplicate row, manual trigger or model change cannot reset the budget. Each attempt asks for all opportunities together.

| Run counter | What it counts |
| --- | --- |
| `model_calls` | Outbound HTTP attempts measured at the transport, including failures |
| `successful_generations` | Completed generated candidates, including those rejected by local validation |
| `validated_assessments` | Committed validated decisions, including supported abstentions |

Two 503 responses followed by one valid three-opportunity response produce totals of **3 attempts, 1 generation and 1 validated assessment**. A reservation alone counts as zero requests. A blocked or incomplete response counts as zero successful generations. If a worker restarts after saving a reply, it can validate the reply locally without generating again. Older runs retain nulls for counters that were never measured.

- **Before inference.** Ambiguous identity requests a domain. Collection failure gets a later retry with bounded backoff. Missing browser evidence prevents generation. Discovery targets 90 seconds per company, four basic searches and eight page visits, including at most two browser visits.
- **Transient failures.** For HTTP 500, 502, 503, 504 and temporary 429 responses, the [retry policy](scout/retry.py) uses exponential backoff with jitter of 15–30 seconds after attempt 1 and 30–60 after attempt 2. Longer Retry-After or RetryInfo delays take precedence. The next eligible scan rechecks the input, original model, shared cooldown and saved interactive evidence. A private digest binds each new reservation to the exact ordered evidence and interactions. An authorized legacy assessment gets this digest at authorization. Reusing the packet avoids another search. The actual wait depends on when a scan runs.
- **Audit.** Inspect `model_attempts` privately by research key and owning run. Each `attempt_no` retains the state, measured requests, HTTP status, `error_kind`, `retry_eligible`, `next_retry` and available provider ID. Preserve all reservations. Transport counts cannot prove remote execution after a lost response.
- **Sheet failure.** A later scan can sync the stored decision after backoff. Reordered rows are located by UUID. The worker skips edited or missing targets. A new verified domain or country creates a different research key.
- **Free-tier capacity.** [Tavily](https://docs.tavily.com/documentation/api-credits) allows 1,000 monthly credits on its free plan. Four basic searches per discovery would consume that allowance in 250 discoveries before other usage. [Neon Free](https://neon.com/pricing) limits compute and storage. Monitor provider quotas, the [Actions allowance](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) and Northflank Sandbox capacity. There are up to 96 scheduled starts per day. Each pipeline job has a 25-minute timeout. Cold starts, image builds and GitHub queue delays can extend the wait.

### Read-only recovery report

Use an authorized, private operator connection in `DATABASE_URL` and the configured `SHEET_ID` and `GEMINI_MODEL`. Run this in the worker environment. The web role has no access to receipts.

```bash
python -m scout.recovery --dry-run
python -m scout.recovery --dry-run --id "$ASSESSMENT_UUID"
```

The command works on both schema versions and opens a repeatable-read, read-only transaction. Before migration it reports one available slot per key, unknown membership and no provider retries. It emits assessment UUIDs, membership, status, category, measured requests, safe timing, next action and eligibility. A null membership means no completed snapshot is available. `additional_calls` counts follow-up requests for the next eligible scan, at most one per key and zero for terminal outcomes. `remaining_slots` reports unused reservation slots. Unused capacity alone never grants permission to retry. The report never contacts a provider, opens the Sheet, changes a decision or prints a receipt.

| Persisted condition | What happens on a scan |
| --- | --- |
| Collection incomplete with no attempt | Recollect when due, rotating the planned documents. Allow three rounds of the new collector, with waits of at least 10 and 20 minutes. After that, review access or correct the input. Replaced packets remain private in the collection archive. |
| Deferred | Reuse the saved packet at eligibility. Admission runs before reservation. A synced pending status still wakes. |
| Received | Validate the saved original against the original packet locally. Keep the raw receipt even when rejected. |
| Confirmed transient provider error | Wait until eligible for a later scan. The third failed attempt closes the budget. Older failures require explicit authorization below. |
| Exhausted quota or permanent error | Stop. A daily quota, zero allowance or billing restriction remains terminal even with a retry hint. |
| Invalid output | Keep the receipt. The report may check it locally, but cannot promote it. Never generate again or repair missing citations. |
| Pre-dispatch failure | Inspect configuration and the zero-request reservation. No automated reuse. |
| Uncertain or interrupted ownership | Check the owner and provider accounting privately. Never redispatch automatically. |
| Pending Sheet write | Retry the saved projection on its own schedule, with a fresh UUID and input check. |

By default, a positive provider delay or two consecutive responses in the set 429, 500, 502, 503 and 504 pause new inference for the configured Gemini model. All 429s contribute to this shared cooldown, even when exhausted quota blocks further retries for the affected key. With no hint, the second response starts a roughly two-minute pause, doubling up to an hour with jitter. A lone unhinted 429 permits the next company. Workers serialize admission through response storage under a database lock. Due pending rows go first. A real eligible company tests recovery, with a bounded pause if its worker dies. Service recovery clears the streak. The workflow never waits out a cooldown.

For an earlier pause on service unavailability, pass `SCOUT_COOLDOWN_SECONDS` to the migrated worker process. An integer from 1 to 3600 enables a pause after the first HTTP 503 and sets the initial backoff before jitter. Missing or invalid values retain the default policy. A valid provider delay takes precedence. The checked-in workflow uses the default.

Each scan logs one JSON event per input with an opaque correlation ID, collection mode, retry index, evidence counts, stage, outcome, HTTP attempts for this row, and Sheet sync status. A cached row can have a previous provider status and zero new requests. A skip reason distinguishes sync backoff from collection or provider delays. A pending Sheet write has its own `sync_retry` time. The assessment’s `next_eligible` time stays independent. The dry report shows the current model pause in `cooldown_until` for deferred or retryable work. Deferred Sheet rows show the earliest scan time known at the last write. The assessment link reflects later extensions. The `new_rows` counter includes recollections. Discovery passes the persisted failure count to the browser planner, which rotates through fresh pairs of documents on longer lists.

The generation schema limits citations to the packet and requires an exact browser observation tied to an unsorted candidate fact or the abstention. Existing saved decisions still require a supported inline browser citation. The original candidate fields remain the public and Sheet projections. The detail view flags questionable historical wording for human review without silently replacing it. Text checks are conservative heuristics. Review meaning, consent, scope and linkage against the cited sources.

### Recover an existing provider failure

The migration preserves each legacy reservation as attempt 1 and leaves provider failures on hold. After rollout approval, use the dry report to review each assessment separately. For CircleCI and New Relic, confirm the actual UUID, a synced Sheet mapping, a transient error and intact original evidence independently. A completed workbook snapshot must include the key if one exists. A legacy 429 requires preserved evidence of a temporary rate limit. Company names and status codes alone cannot grant eligibility.

On an isolated test database, or after explicit production authorization, select one UUID at a time.

```bash
python -m scout.recovery --dry-run --id "$ASSESSMENT_UUID"
python -m scout.recovery --authorize-retry --id "$ASSESSMENT_UUID"
python -m scout.recovery --dry-run --id "$ASSESSMENT_UUID"
```

The middle command changes database eligibility only. It sends no provider request and performs no Sheet write. A later scan rechecks the row, budget and admission rules before using at most two remaining attempts across separate scans. Success, invalid output, uncertain execution, exhausted quota and missing browser evidence cannot be overridden. Never delete attempts, edit a reply or change the rubric to obtain another call.

### Rollout and rollback for the owner

1. Before an authorized database upgrade, back up the database and record both previous image digests. Pause new scans and let active owners finish. The migration changes the attempt key to include its ordinal. Apply the schema as migration owner, then apply and verify grants as in [Create Postgres roles](#1-create-postgres-roles). Keep the worker on a direct session connection. Confirm the web role can select safe membership and cannot read snapshots, archives, raw attempts or Sheet IDs.
2. Run the dry report. Check the configured workbook, model and database alignment privately. Use compatible worker and web images. Allow a separately authorized complete scan to establish the first snapshot. The first scan can spend normal collection and generation budgets.
3. Check the number of current assessment keys separately from Sheet UUIDs. A full validated read replaces the scoped membership atomically. Edits, deletions and aliases retain historical deep links. A failed read leaves the previous snapshot intact. Before the first snapshot, the API reports `awaiting_snapshot`.
4. Verify GitHub's default branch, enabled workflow, event, job step, revision and matching worker run ID. Manual dispatch and push CI cannot demonstrate a scheduled execution. A completed scan can include failures. A clean scheduled scan has zero failures and zero newly deferred writes. Skips prove no new work on those rows.
5. For rollback, pause inference and keep the migrated tables, views, grants, reservations and receipts. Use only images compatible with multiple attempts per key. Keep older workers stopped. Recheck the report and pending writes before resuming.

## Verification results

| Check | Observed on 30 December 2026 |
| --- | --- |
| Push CI | [Run 52810024793](https://github.com/saurabhburnwal/lh2-scout/actions/runs/52810024793) passed 175 tests on `f80c993` before the discovery and citation changes. [Check the latest push](https://github.com/saurabhburnwal/lh2-scout/actions/workflows/ci.yml) for the current result. |
| Controlled tests | Fixture A uses one counted test request and preserves three opportunities through Postgres, the API and the browser, with a count of three on one simulated Sheet row. A separate test rejects a citation borrowed from another opportunity, persists the failure and verifies a rerun makes no additional model request or Sheet write. |
| Live public pages, collection only | With search and inference disabled, Chromium revealed passages on Datadog, GitLab and Zendesk within the two-document browser limit. This check did not establish independent corroboration or generate new verdicts. |
| Dashboard dispatch | [First run](https://github.com/saurabhburnwal/lh2-scout/actions/runs/52776073649) synced two rows including one collection failure. Mixpanel produced one opportunity from one request. The [overlapping run](https://github.com/saurabhburnwal/lh2-scout/actions/runs/52776247650) skipped all seven rows with zero additional requests or writes. Both runs were manual. |
| Live integrations, locally served | Postman produced one Investigate recommendation at Medium confidence from one provider request. A fresh Postgres read, API, rendered detail and authenticated Sheet agreed. An unchanged two-row rerun skipped both rows with zero new generation attempts and zero writes. |
| Northflank dashboard and live integrations | A local production Docker worker processed PostHog and Twilio at `3f1ee41` with real public pages, Gemini, Neon and authenticated Sheets. Two HTTP generation attempts were measured, one per fresh company. PostHog produced two separately cited opportunities. Twilio returned a supported abstention. All ten output fields per row matched the saved assessments, and both opportunities were verified in the deployed API and browser. |
| Unchanged inputs | A separate four-row integration synced Amplitude, Datadog, Postman and Intercom. Its immediate rerun skipped all four with zero additional model requests and zero Sheet writes. |
| Failure isolation | BrowserStack's live reply lacked a browser citation and was rejected. Sentry, HubSpot, Stripe and Atlassian each received a provider HTTP 503. No generation was retried. Zendesk and GitLab lacked a qualifying browser passage and used zero model requests. Intercom produced a low-confidence abstention. All nine authenticated test rows matched their database, API and UI results. |

The earlier Postman, PostHog, Twilio and failure-isolation trials used local worker containers. Check [the research workflow](https://github.com/saurabhburnwal/lh2-scout/actions/workflows/pipeline.yml) for actual dispatch and schedule outcomes. The first manual attempt was cancelled during the build before Sheet access to move the workbook ID into Actions secrets.

**Next improvement.** Add a review queue for disputed claims and unclear data rights. A reviewer could record exactly which cited statement needs confirmation and carry that question into outreach while preserving the original assessment and request history.
