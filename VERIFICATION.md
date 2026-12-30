# LH2 Scout | Verification procedure

The person checking the work should be able to reproduce it from a fresh checkout. Record actual results in [PROOF.md](PROOF.md). A green unit test and a working external integration answer different questions. Label them separately.

**Recovery change · local verification only.** Use disposable Postgres schemas, isolated Sheet fixtures and a counting provider transport. Keep production data, credentials, deployment and live triggers untouched. Record live checks separately only after authorization.

## Evidence rules

- **PASS** requires the observation specified below on the current revision with a reproducible command, URL, run ID or sanitized artifact. **FAIL** means an assertion was exercised and failed. **BLOCKED** names a missing external prerequisite. **NOT RUN** means no attempt has been made.
- Store proof privately unless it is safe to share. Keep raw HTML, tokens, credentials, database connection strings, reviewer codes, private payloads and sensitive Sheet contents out of logs, screenshots and public commits. Redact URLs with access parameters.
- Use the actual deployed application for live checks. Fixtures must enter at external boundaries. A fake implementation that returns the expected final decision skips the system under test.
- Use fresh domains for new-request checks. Record the before and after state. Count outbound generation attempts at the HTTP transport and reconcile them with worker events. A counter incremented once inside a high-level function cannot reveal SDK retries.
- Keep the test command, commit, time, input fingerprint, trigger, observed result and expected result. For private checks use opaque references. Do not invent missing identifiers.

## V01 · Reproducible build and secret handling

From a clean checkout install pinned dependencies, run lint and tests, then build both container targets. Standardize on these commands where possible and document the actual equivalents for an existing repo.

```bash
git rev-parse HEAD
git status --short
python -m ruff check .
python -m pytest -q -ra
docker build --target web -t lh2-scout-web .
docker build --target worker -t lh2-scout-worker .
```

Require the push checks to run the opportunity and call-count regression tests using an isolated Postgres service and a local JavaScript browser fixture. Provider and Sheets doubles may run in CI with no live keys. Confirm the web container binds the host port and the worker can launch its matching Chromium. Inspect tracked files, staged diff, Docker context exclusions, logs and client requests for exposed secrets without printing values. Required tests must execute. Report skipped tests individually.

## V02 · Authenticated, unattended Sheet round trip

1. Use a second editor session to add an unfamiliar company to the live demo Sheet. Record the input, time and starting row count privately. Keep the worker and app unchanged.
2. Wait for a real scheduled run. No manual trigger or restart during this check. Verify the same row acquires a UUID and the result fields. Verify editable input columns remain untouched.
3. Open the assessment link. Compare primary dataset, fit, confidence, evidence, reason, follow-up and count with the saved result.
4. In a disposable copy, sort rows while work is in progress. Confirm the right UUID receives the result. Edit or remove a company during processing. A stale verdict must never land on the changed row. Test a formula-like model value and verify that it remains literal text.

## V03 · Durable Postgres state

Apply migrations twice safely. Process a row, stop the original worker, restart the app and query the same assessment from a fresh process. Verify one assessment per research key, the stored array and all referenced evidence records. Confirm prior rows remain readable with application caches cleared. A local in-memory store cannot pass.

Repeat the migration over the old single-attempt schema with saved successes, failures and receipts. Verify original records become attempt 1 without granting a retry. Preserve unknown historical run counters as null. Reject a duplicate ordinal or attempt 4. Confirm the reader cannot read private receipts and neither runtime role can delete reservations.

## V04 · Real discovery and browser evidence

Use both a genuine public page and the JavaScript-only fixture C11 in [TEST-CASES.md](TEST-CASES.md). Capture the public URL, rendered interaction, excerpt, method, retrieval time and ID used by the assessment. Disable browser collection in a controlled negative test and prove that HTTP alone cannot satisfy the browser requirement. Confirm corroborating sources do not all repeat one origin. Inspect each factual statement against its passage and product scope. Test ambiguity, sparse evidence and safe handling of blocked pages.

## V05 · HTTP attempts, successful generations and validated assessments

Run these cases with a counting test transport. Reconcile each request with a committed reservation and the run's `model_calls`. Count completed generated candidates in `successful_generations` and saved decisions including abstentions in `validated_assessments`. Check cumulative `model.requests` from company detail. Preserve sanitized transport counts and provider identifiers when available. For a separately authorized live check, verify one eligible fresh company and one unchanged rerun with the real provider.

| Scenario | New outbound generation attempts | Required check |
|---|---:|---|
| Fresh eligible company, 0 / 1 / 2 / 3 candidates | 1 for each independent case | One response contains the complete list. No separate summary, repair or verification calls. |
| Two duplicate rows and overlapping runs for the same fresh key | 1 total | One reservation wins. Both input rows can use the saved decision. |
| Two different eligible companies in one batch | 2 total | Each has its own request and evidence. |
| Cached rerun or pending-write retry | 0 | Assessment, evidence and provider count stay unchanged. |
| Ambiguous name or insufficient collection | 0 | Explain the missing input or source. |
| Invalid JSON, bad IDs, fourth opportunity, exhausted quota or permanent provider error | 1 for each fresh case | A second request would make the test fail. An invalid generated candidate counts as a generation and zero validated assessments. |
| Worker disappears after dispatch | At most 1 total | An uncertain outcome blocks redispatch. No fabricated successful receipt. |
| One or two 503 responses followed by success on due scans | 2 or 3 total | Retain every failure, one generation and one validated assessment. Reuse the interactive evidence packet. |
| Three confirmed transient failures | 3 lifetime | No further eligibility. Later scheduled scans, duplicate inputs and manual triggers cannot obtain attempt 4. |
| Temporary 429 then success | 2 over separate scans | Honor the longest applicable provider delay, local backoff and shared cooldown. An exhausted quota with a delay hint remains terminal. |

Ensure a provider stub that returns 429 before a hypothetical success observes exactly one request in the first scan. This catches implicit retries. Before the next eligible scan, inspect `attempt_no`, HTTP status, `error_kind`, `retry_eligible` and `next_retry` on a fresh connection. Verify 15–30 then 30–60 seconds of jittered backoff before applying longer Retry-After or RetryInfo delays. A reservation alone records zero HTTP requests and zero generations.

## V06 · All opportunities survive every layer

Run A, B and the mutations in [TEST-CASES.md](TEST-CASES.md). Compare normalized candidates by dataset and workflow across the provider response, validated output, a new database connection, GET company details and actual rendered sections. Check all fields independently. Record any permitted confidence adjustment with its reason. Truncation, accidental merging, reused questions and shared evidence unrelated to a candidate fail the check.

For the three-candidate fixture expect 3 stored, 3 returned, 3 visible, 1 Sheet input row and 1 model request. Verify the highest-ranked result wins even though it arrives second. Test that removing corroboration lowers confidence. Check that a malformed fourth element rejects the response. For zero candidates verify the reason, evidence, question, null primary and LOW confidence. Use separate real-provider observations for live proof.

### Ready-to-use assertion for fixture A

Copy this helper into the integration tests. Pass the first valid response in [TEST-CASES.md](TEST-CASES.md) as `expected`. Instrument the provider transport independently. Read `db` with a fresh connection, `api` from the HTTP response and `ui` from the expanded rendered sections in Playwright. Each is a list of opportunity objects projected into the contract fields. Remove display metadata and normalize labels only. Read the six selected Sheet cells back into a dict using the keys below. Never construct the observations from the expected fixture. Run the helper with pytest assertions enabled.

```python
def check_mixed_result(expected, attempts, db, api, ui, sheet):
    import json

    assert attempts == 1, f"Observed {attempts} outbound requests"
    raw = expected["opportunities"]
    assert len(raw) == 3
    # Fixture A intentionally puts the winner second.
    ordered = [raw[1], raw[2], raw[0]]
    assert [item["fit"] for item in ordered] == [
        "PRIORITIZE", "INVESTIGATE", "DEPRIORITIZE"
    ]
    assert len({id(raw), id(db), id(api), id(ui)}) == 4, "Read each layer independently"

    def project(item):
        return {
            key: item[key]
            for key in ("dataset", "workflow", "ai_task", "fit", "confidence",
                        "confidence_reason", "facts", "rationale", "limitation", "follow_up")
        }

    for layer, actual in (("Postgres", db), ("API", api), ("dashboard", ui)):
        assert len(actual) == 3, f"{layer} lost or added an opportunity"
        for index, (observed, wanted) in enumerate(zip(actual, ordered)):
            left = json.dumps(project(observed), sort_keys=True, ensure_ascii=False)
            right = json.dumps(project(wanted), sort_keys=True, ensure_ascii=False)
            assert left == right, f"{layer} differs from fixture at position {index + 1}"

    winner = ordered[0]
    assert int(sheet["opportunity_count"]) == 3
    assert sheet["primary_dataset"] == winner["dataset"]
    for key in ("fit", "confidence", "follow_up"):
        assert sheet[key] == winner[key], f"Sheet mixed candidate fields at {key}"
    assert sheet["assessment_url"].startswith("https://")
```

This helper assumes the unchanged fixture A, including its supported confidence levels. Exercise ranking adjustments in separate tests. Deliberately feed the helper a two-item UI result once and confirm it raises an assertion. The helper checks supplied observations. It cannot attest to where they came from, so retain independent browser and transport evidence.

## V07 · Recovery and idempotency

In an isolated integration environment deliberately fail the first Sheet write after Postgres commits. Kill the worker, start a new process, restore write access and run again. Assert the saved verdict is synced, the Sheet row count is stable and no new model request occurs. Repeat after simulating a lost write acknowledgement. Test two workers competing for one key. Check a different official domain triggers fresh identity resolution and never receives the old assessment.

Run C16–C23 against the migrated schema. Restart during backoff and check a premature scan sends nothing. Race two workers for the due retry, confirm one new dispatch, then check an unchanged synced rerun issues zero requests and zero Sheet writes. Compare original evidence IDs, hashes and browser interaction before and after recovery. Missing or altered evidence must block reuse.

Dry-run a legacy provider failure in the isolated database and verify no writes. Authorize that UUID only, count zero provider requests from the command and check the next scan rechecks membership, input, model and budget. Retain attempt 1 and its receipt. Verify unrelated keys, uncertain outcomes, invalid output, successful generations and hard quota failures cannot be released by this action.

## V08 · Failure isolation and hostile inputs

Mix a healthy company, a broken site, a source returning 429, a name collision and a blocked page. The healthy company completes. The others expose distinct, accurate statuses. Bound retries on source and sync errors. Use an isolated test double to reject private addresses, unsafe redirects and browser subrequests without making private network requests. Confirm a page instruction cannot alter policy, read secrets or cause side effects. Test unauthorized Run now, double-clicks and invalid inputs.

## V09 · GitHub automation

Record separate GitHub run links or IDs for **push**, **schedule** and **workflow_dispatch**. Verify CI runs on every push and that a separate workflow performs real scheduled work on the default branch. For the schedule capture a newly added row that reached a verdict. A YAML file or manual run alone proves no scheduler behavior. Check a manual trigger during another run cannot duplicate research.

## V10 · Deployment and application

From an independent browser open the real URL, query health, trigger a protected run, follow the returned ID and inspect a company. Test dispatch failure and empty results. Verify displayed state corresponds to real backend events. Reload the dashboard and expand each candidate, inspect the source links and compare with the Sheet. Verify browser data and public logs contain no secrets. Confirm the tested revision matches the deployed build.

## V11 · Release

Use [RELEASE.md](RELEASE.md). Reproduce the README setup, confirm actual free-tier use, inspect all four deliverables and ensure the video runs 3–5 minutes. Include truthful limitations and evidence. Record the reviewer access checks. A missing external prerequisite leaves the release PARTIAL while the engineering work can continue.
