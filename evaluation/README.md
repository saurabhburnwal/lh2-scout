# Does the decisive passage reach the first two results?

This benchmark replays frozen public page text through Scout’s production `_passages` function. Two is the per-page evidence limit. A hit requires one exact excerpt in the first two candidates to match **every** semicolon-separated pattern for that case, ignoring case. The pattern checks whether a target made it through selection. A reviewer still needs to check its meaning and relevance.

## Results from 30 December 2026 UTC

The baseline was `9433ba0`. The same baseline HTTP reader captured both sets. The baseline and revised selectors received identical page text within each comparison. The production worker never reads these files.

| Set | Pages read | Target in page | Baseline top two | Revised top two |
| --- | ---: | ---: | ---: | ---: |
| [Development cases and source URLs](signals.csv) | 17/20 | 15/20 | 7/20 | 15/20 |
| [Held-out cases and source URLs](holdout.csv) | 7/8 | 7/8 | 3/8 | 4/8 |

The 20 development targets were set before measurement. The team used their failures to refine the ranking. The separate eight-company set was defined after freezing the ranking and before capturing those pages. Only one additional held-out target reached the first two results. A larger independent sample is needed to estimate the effect on new sites.

- **Development gains** included the scope of Linear’s customer submission license, GitHub’s audit history window and the Datadog audit retention entry. Tempus returned HTTP 429, Signal returned HTTP 403 and the Proton request failed. The captured Zapier and Cloudflare text lacked a single line matching all target terms.
- **Held-out results** improved for Twilio from fourth to first. Atlassian, Anthropic and Plausible remained in the first two. Dropbox moved from sixth to fourth, New Relic reached twelfth and Intercom still missed the returned list. Vercel returned an unsupported format.

All denominators include unavailable pages. These single-page checks leave URL discovery, cross-page ranking, browser interaction, generation, Sheet sync and human fit agreement unmeasured. A company name or a matched phrase earns no automatic business verdict.

### Separate public collection checks

With search and inference disabled, the local production collector found a new, rendered passage on each of these four public documentation sites in its final run on 30 December UTC. Each case used two browser documents. The sites were used during development, so this check demonstrates the browser path on known examples.

| Starting page | Page reached by clicking a control |
| --- | --- |
| [Datadog](https://docs.datadoghq.com/) | [Getting started with integrations](https://docs.datadoghq.com/getting_started/integrations/) |
| [PostHog](https://posthog.com/docs/session-replay) | [Session replay privacy](https://posthog.com/docs/session-replay/privacy) |
| [Linear](https://linear.app/docs) | [Airbyte](https://linear.app/docs/airbyte) |
| [GitLab](https://docs.gitlab.com/) | [Error tracking](https://docs.gitlab.com/operations/error_tracking/) |

In an additional HTTP-only check, manually supplied publisher pairs produced two source groups for Linear and PostHog with Airbyte, and GitLab with Sentry. Scout rejected the TechCrunch candidate for OpenAI because of a press-release reference. Shutterstock’s homepage returned HTTP 403. These checks exercise candidate filtering and packing. Search still has to find the pages, and a reviewer must verify whether they corroborate the same claim.

### Recollection with live search on 31 December 2026

On a separate development check, the first recollection attempt for GitLab and Zendesk returned independent sources but no new browser passage. A redirected search result could use both browser visits. Multiple controls on the same page could also consume all three clicks without changing its text.

Scout now keeps raw reference files in the HTTP queue, gives directly linked official guides a turn when search hits dominate the retry queue, and tries a same-host article after two controls fail to change the page. In the live retest with search enabled, each company used three searches, eight visits and two browser documents.

| Company | New passage reached by clicking | Retained passages | Publisher groups |
| --- | --- | ---: | ---: |
| GitLab | [API documentation](https://docs.gitlab.com/api/) | 8 | 2 |
| Zendesk | [Promptable analytics](https://www.zendesk.com/in/blog/product-news/promptable-analytics/) | 8 | 3 |

These sites informed the changes. This check covers retrieval only. No model request, database update or Sheet write was part of the measurement. Each claim still needs its own supporting citation.

### Capture and replay

Run from the repository root with the development dependencies installed. Only `capture` contacts websites. It uses Scout’s public HTTP reader and blocks redirects outside each publisher. It writes a new local snapshot containing normalized text. Keep the snapshot private. A later capture can differ as pages change.

```bash
root="$PWD"
python="$root/.venv/bin/python"
work="$(mktemp -d)"
git archive 9433ba0 scout | tar xf - -C "$work"

# Capture and score using the archived package. Use the same benchmark module for both revisions.
(
  cd "$work"
  export PYTHONPATH="$root"
  "$python" -m evaluation.benchmark capture pages.json
  "$python" -m evaluation.benchmark capture --holdout holdout.json
  "$python" -m evaluation.benchmark measure pages.json
  "$python" -m evaluation.benchmark measure --holdout holdout.json
)
"$python" -m evaluation.benchmark measure "$work/pages.json"
"$python" -m evaluation.benchmark measure --holdout "$work/holdout.json"
```

Compare the snapshot and manifest hashes before comparing ranks. The reports contain no source excerpts. A result of `lower` gives the first matching rank beyond two. A `miss` means at least one original line contained the target but the selector returned no matching excerpt. An `absent` target was missing from the captured lines. An `unavailable` page failed collection.

| Captured input or frozen selector | SHA-256 |
| --- | --- |
| Development snapshot, 19:58 UTC | `30c80309465ca1f34f241fd3bb3c686623a1da0034703b5e984f03be2053dccc` |
| Held-out snapshot, 20:01 UTC | `e88965bfce8e1d2331ce3bec86614f17b338db6777313988a06dc338d230e3de` |
| Revised `scout/discovery/__init__.py` at freeze | `6425942161c148d3f1d7b24dd6c7ac7454eca9f44f444c3a37ea5bc7b84c3b13` |
| Revised `scout/discovery/signals.py` at freeze | `0e8f1ac32d6506058aaf063856607b52e305273a813fcb45aeb4d4090305b8f7` |

Later changes to cross-page ranking, identity checks and browser navigation left the frozen per-page selector unchanged. Replaying both snapshots after those changes produced byte-identical measurement reports.

## Score saved decisions independently

No independent human labels were available for this run. To evaluate a separate assessment set, prepare two private files.

1. **Assessments.** Use a JSON array of sanitized company detail responses with one unique `id` and `status` per assessment. For completed decisions retain `evidence[].id`, `evidence[].source_group`, and each opportunity’s `dataset`, `fit` and `facts[].evidence_ids`. Remove raw responses and private fields. Optional top-level `elapsed_ms` and `duplicate_writes` must be measured nonnegative integers. Omit unknown values.
2. **Reviews.** Use a CSV with the header `id,dataset,expected_fit,support`. Have an independent reviewer label the expected decision before seeing the prediction. Use one row per dataset and match names ignoring case and surrounding spaces. Use a blank dataset for `INSUFFICIENT_EVIDENCE`. Keep the original labels frozen. In a working copy, review the cited passages and add one character per stored fact in order. Mark supported facts with `Y`, unsupported ones with `N` and unreviewed ones with `?`. Either review field can be blank.

```bash
.venv/bin/python -m evaluation.benchmark review private/assessments.json --labels private/reviews.csv
```

Fit agreement uses matched predictions only. Check unmatched and unlabelled counts alongside the rate, especially if a dataset was omitted or the model abstained. Claim support includes only marked facts. Two distinct source groups indicate citation breadth, which still requires checking that both support the same claim. Provider errors and completion with a decision or abstention use all submitted assessment IDs. Missing measurements and labels produce unscored values. Omit `--labels` to report operational metrics alone.
