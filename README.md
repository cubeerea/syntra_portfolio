# Syntra // Pre-Bill Audit Harness

**An FDE pre-deployment evaluation and HITL triage workbench. It is not a SaaS clone.**

> Unofficial proof-of-work built for a Forward Deployed Engineer application to Syntra (YC S24). Every chart is **synthetic**. There is no PHI and no affiliation with Syntra.

Live demo: **https://syntra-audit.vercel.app** · Screenshots: [`docs/screenshots/`](docs/screenshots/)

![Workbench](docs/screenshots/workbench.png)

## What this is

Syntra's wedge is reconciling unstructured clinical notes against structured CPT/ICD-10 claims *before* they reach the clearinghouse. Its production environment sits behind HIPAA and SOC 2 walls. So instead of cloning the UI, this repo builds what an FDE would use during a customer's first 90 days:

| Onboarding phase | What the harness does |
|---|---|
| **Day 0: retroactive audit** | Replays 25 multi-specialty encounters through the auditor and scores it against ground truth |
| **Day 30: HITL biller copilot** | Biller triages each chart with `A` approve, `R` dismiss and `J`/`K` navigation; metrics update live |
| **Day 90: autonomous submission** | The confidence slider shows which charts would auto-submit at a given threshold |

## Three architectural principles

1. **Deterministic rules first, LLM reasoning second.** Binary coding violations are caught in under 1 ms for $0, with no probabilistic variance. These are Modifier 25 (R1), ICD-10 laterality (R2), NCCI column-1/column-2 unbundling (R3) and the psychotherapy add-on time gate (R4). The LLM only judges what needs clinical language understanding: E/M MDM leveling, negation and history traps, and LCD medical necessity. The LLM is told which rule findings already exist, so it never duplicates them.
2. **Programmatic citation verification on every clinical quote.** Every LLM finding must cite a `verbatim_quote`. Stage 3 checks it is a substring of the note: exact match first, then whitespace-normalised. A quote that still can't be found is marked `quote_verified=false` and its confidence is capped at **0.65**. That routes the chart to human review whatever the autonomy setting.
3. **Alert fatigue is measured, not assumed.** False-positive rate on the clean controls is a headline metric, next to precision and recall. A copilot that cries wolf won't earn the Day-90 autopilot.

```
Vue 3 SPA (Vite + Tailwind) ──static JSON baseline──▶ instant first load
        │  "Re-run Live Audit" only
        ▼  HTTPS POST
AWS Lambda Function URL (Python 3.12, reserved concurrency 2, layered rate limits, $7/month spend cap)
  Stage 1  audit_core.run_rule_engine   R1–R4                 <1 ms, $0
  Stage 2  Claude Haiku 5.5              JSON-schema output    ~0.5–1 s
  Stage 3  audit_core.verify_quotes      substring check       <1 ms
```

## Cost controls: in-code spend cap and rate limits

The Anthropic Console's spend limit covers a whole organization. So this project enforces its own **$7.00/month** cap in code (`backend/spend_guard.py`), whatever else the organization runs.

- **Reserve, call, settle.** Before every Claude call, the guard atomically reserves a worst-case cost: about 3 characters per token for the input, plus the full `max_tokens` of output at list price. The reservation is refused if it would push the month past the cap. After the call, the reservation is replaced with the exact cost from `response.usage`, priced at whichever model actually served it.
  - Rejected 4xx requests are not billed, so they release the reservation.
  - Timeouts and 5xx errors keep the full reservation, because they might have been billed.
- **Fails closed.** On Lambda, the ledger is a DynamoDB table. It is shared by every container and survives cold starts, and it fits inside the always-free tier. If the ledger is unreachable, or no table is configured, the LLM stage is refused.
- **Graceful degradation.** Once the cap is reached, the API still answers with deterministic rule findings and `llm_status: "budget_exhausted"`, and the UI explains why.
- **Visibility.** `GET /budget` reports this month's spend and the remaining budget. Each live audit's latency tooltip shows that call's cost.
- **Layered rate limits.** Every 429 carries a `Retry-After` header and a `scope`. All limits can be changed through env vars.

  | Scope | Default limit | Where it's counted |
  |---|---|---|
  | `ip` | 10 per minute per client | in memory, sliding window |
  | `container` | 20 per minute per warm container | in memory, sliding window |
  | `global_minute` | 30 per minute | shared store, fixed window |
  | `global_day` | 1,000 per day | shared store, fixed window |

  Lambda reserved concurrency (2) caps parallelism underneath all of these.
- **Local runs.** The local server and the `--live` generator use a file ledger at `.budget/ledger.json`, which git ignores. To make them share the deployed ledger, set `BUDGET_TABLE`. The generator stops without writing anything if the budget runs out partway through a run.

## Evaluation methodology

- **Dataset:** 25 encounters across 7 outpatient specialties, built by *seed-and-mutate*. `scripts/generate_benchmark.py` writes 7 golden, compliant charts. It then clones them and applies documented mutation functions to produce 18 adversarial cases: E/M undercoding, missing modifier 25, laterality mismatch, NCCI unbundling, the negation trap, LCD gaps, missing modifier PT, and missing psychotherapy time. Each encounter keeps its `ground_truth.mutation` and `seed_id`, so every label can be traced. Each chart also ships a messy, pipe-delimited legacy EHR export to show the ingestion and normalisation step.
- **Scoring:** encounter-level. An encounter is *flagged* if it has at least one non-dismissed finding.
  - Precision = TP/(TP+FP), Recall = TP/(TP+FN), FP rate = FP/(FP+TN) over the clean controls.
  - Citation grounding = the share of findings with a verified quote.
  - Once a biller dismisses a flag, that human decision becomes the label. In production, adjudication *is* the ground truth.
- **Routing:** a chart is `AUTO-SUBMIT READY` only if every quote is verified **and** its lowest finding confidence is above the threshold (0.70–0.99). Everything else goes to `HITL REVIEW REQUIRED`.
- **Dollar impact:** illustrative 2026 Medicare-like rates, *not a real fee schedule*.
  - Undercoding = revenue recovered.
  - Denial or compliance risk = the billed amount that would be denied or clawed back.
  - For live LLM findings, the server recalculates undercoding deltas from the fee schedule rather than trusting the model's arithmetic.

### Baseline provenance and results (read this)

The committed `benchmark_25.json` has `"source": "live"` and was generated on 2026-12-04 by `scripts/generate_benchmark.py --live`:

1. Claude Sonnet 5.5 rewrote each seeded note into more natural clinical prose. The lines carrying each planted error had to come through verbatim. If any check failed, the seed text was kept instead; all 25 rewrites passed.
2. The **real pipeline** ran on every chart: Stage 1 rules, Claude Haiku 5.5 and the Stage 3 verifier.

The full run cost **$0.30**, metered by the in-code spend cap.

| Metric (encounter-level, 25 charts) | Result |
|---|---|
| Precision | **100%** (17/17) |
| Recall | **94.4%** (17/18) |
| False-positive rate on the 7 clean controls | **0%** (0/7) |
| Citation grounding (verified quotes) | **100%** (18/18 findings) |
| Charts auto-submitted at threshold 0.70 / 0.90 / 0.99 | 25 / 20 / 8 |

What the model got wrong is the interesting part:

- **Miss: ENC-019 (negation trap).** The note says the patient *denies* chest pain, and the 2022 MI was *ruled out*, yet the claim still codes active angina I20.9. Haiku didn't flag it. This is the hardest category in the set: no deterministic rule can catch it, and it's where a stronger model, or a dedicated negation check, would earn its cost.
- **Extra finding: ENC-020.** Haiku correctly caught the LCD problem: a screening echo has no qualifying indication. It also suggested upgrading the visit to 99214 at confidence 0.75. That suggestion isn't in the ground truth. Because its confidence is low, the chart goes to a human at any threshold above 0.75, which is how the routing is meant to work.

Regenerating with `--offline` instead writes the hand-authored seeded baseline. The UI then shows a `SEEDED BASELINE` badge. That baseline deliberately includes one false positive with a paraphrased quote, and it scores precision 94.7%, recall 100% and false-positive rate 14.3%.

## Repo layout

```
backend/
  audit_core.py          Stage 1 rules (R1–R4) + Stage 3 verifier + fee schedule (stdlib only)
  lambda_handler.py      Function URL handler: rules → Haiku → verify; rate limit, size limit
  local_server.py        stdlib dev server on :8787 (adds CORS for localhost:5173)
  template.yaml          AWS SAM: py3.12, 1024 MB, 15 s, reserved concurrency 2, Function URL
  spend_guard.py         $7/month spend cap (reserve -> settle) + shared rate-limit windows; DynamoDB/file ledger
  build_zip.sh           vendors manylinux wheels into a deployment zip
  tests/                 88 pytest tests (rules, verifier, handler, spend guard, benchmark integrity)
scripts/generate_benchmark.py   seed-and-mutate generator (--offline | --live)
frontend/                       Vue 3 + Vite + Tailwind v4 workbench (see src/App.vue)
docs/                           PRD, integration contract, screenshots
DEPLOY.md                       step-by-step AWS + Vercel/Amplify deployment
```

## Run locally

```bash
# backend
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python backend/local_server.py        # :8787; reads repo-root .env; rules-only without ANTHROPIC_API_KEY

# frontend (second terminal)
cd frontend && npm install && npm test && npm run dev   # http://localhost:5173
```

**Hotkeys:**

| Key | Action |
|---|---|
| `A` | Approve |
| `R` | Dismiss as false positive |
| `J`/`K` or `↓`/`↑` | Navigate |
| `Enter` | Re-run live audit |
| `1`/`2` | SOAP / raw EHR view |
| `U` | Undo |

## Deviations from the PRD (and why)

- **No `temperature=0.0`.** Claude Haiku 5.5 rejects any temperature other than the default. Determinism comes from the strict JSON-schema structured output and `effort: "low"` instead.
- **Rule R1 also covers preventive + problem E/M on the same day** (99381–99397 billed with 99202–99215). As written in the PRD, R1 could not catch the PRD's own "preventive + sick visit missing modifier 25" case.
- **R1's minor-procedure list is wider than the PRD's examples.** It includes 12001, 12031 and similar codes, so it matches the repair codes the dataset uses.
- **Rule R2 uses a per-prefix laterality lookup** instead of "last character is 1 or 2". It skips finger codes (S61.2/S61.3), where that character means the finger, not the side.
- **NCCI pairs are skipped when modifier 59/XS/XE/XP/XU is present** on the column-2 code.
- **The latency badge names the real host,** for example "via AWS Lambda" or "via localhost". It doesn't always say Lambda.
