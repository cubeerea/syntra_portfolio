# Syntra // Pre-Bill Audit Harness

A tool for checking clinical charts against their billing claims before submission. It finds coding errors, scores itself against a labelled benchmark, and shows a human reviewer exactly which charts need a look.

**[Live demo](https://syntra-audit.vercel.app)** · [Evaluation](docs/EVALUATION.md) · [Cost controls](docs/COST_CONTROLS.md) · [Design notes](docs/DESIGN_NOTES.md) · [Deploy](DEPLOY.md)

> Unofficial proof-of-work for a Forward Deployed Engineer application to Syntra (YC S24). It is not affiliated with Syntra. All 25 charts are **synthetic**; there is no PHI.

![Workbench](docs/screenshots/workbench.png)

## Why

Syntra checks clinical notes against CPT/ICD-10 claims before the claims reach the clearinghouse. Its production environment sits behind HIPAA and SOC 2, so this repo doesn't clone the product. It builds the harness an engineer would use during a new customer's first 90 days:

| Phase | Harness |
|---|---|
| Day 0: retroactive audit | Replay the charts through the auditor and score it against ground truth |
| Day 30: biller copilot | A biller reviews each chart by keyboard; precision, recall and other metrics update as they go |
| Day 90: autonomy | A confidence slider shows which charts would auto-submit at a given threshold |

## Results

All results come from a live run of Claude Haiku 5.5 on 25 charts: 18 with planted errors and 7 clean. The run cost $0.30.

| Precision | Recall | FP rate (clean controls) | Verified citations | Auto-submit @ 0.70 / 0.90 / 0.99 |
|---|---|---|---|---|
| **100%** (17/17) | **94.4%** (17/18) | **0%** (0/7) | **100%** (18/18) | 25 / 20 / 8 |

- **Miss, ENC-019 (negation trap):** the note says the patient denies chest pain and a past heart attack was ruled out, yet the claim codes active angina (I20.9). No deterministic rule catches this, and it's where a stronger model or a dedicated negation check would pay for itself.
- **Extra finding, ENC-020:** the model correctly flagged a screening echo with no qualifying indication. It also suggested upgrading the visit level to 99214 (confidence 0.75), which isn't in the ground truth. At any threshold above 0.75 the chart goes to a human, as designed.

## How it works

```
Vue 3 SPA ── static JSON baseline ──▶ instant first load
   │ "Re-run Live Audit"
   ▼
Lambda Function URL (Python 3.12 · concurrency 2 · rate limits · $7/mo cap)
  1. Rule engine   R1–R4                  <1 ms   $0
  2. Haiku 5.5     JSON-schema findings   ~0.5–1 s
  3. Verifier      quote ⊂ note?          <1 ms
```

- **Rules first, LLM second.** Errors that are simply right or wrong are caught by deterministic rules, with no variance:

  | Rule | Checks |
  |---|---|
  | R1 | modifier 25 |
  | R2 | ICD-10 laterality |
  | R3 | NCCI unbundling |
  | R4 | psychotherapy add-on time |

  The LLM handles only what needs language understanding: E/M level, negation, and medical necessity under LCD rules. It is told which rules already fired, so it never duplicates them.
- **Every LLM claim is grounded.** Each finding must quote the note. If the quote isn't found in the note (after normalising whitespace), confidence is capped at 0.65 and the chart goes to a human.
- **Alert fatigue is measured.** The false-positive rate on clean charts is a headline metric. A copilot that raises false alarms won't earn autonomy.
- **Spend is capped in code.** The cap holds regardless of organization-level limits:
  - each call reserves its worst-case cost, then settles to the actual cost;
  - when the spend ledger is unreachable, LLM calls are refused (fails closed);
  - when the cap is hit, the API falls back to rules-only findings.

  See [Cost controls](docs/COST_CONTROLS.md).

## Quickstart

```bash
python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements-dev.txt
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python backend/local_server.py   # :8787 · rules-only unless ANTHROPIC_API_KEY is in .env

cd frontend && npm install && npm run dev          # :5173
```

**Hotkeys:**

| Key | Action |
|---|---|
| `A` | Approve |
| `R` | Dismiss |
| `J` / `K` | Next / previous chart |
| `Enter` | Re-run live audit |
| `1` / `2` | SOAP / raw EHR view |
| `U` | Undo |

## Layout

```
backend/
  audit_core.py           rules R1–R4, quote verifier, fee schedule (stdlib only)
  lambda_handler.py       Function URL handler: limits → rules → Haiku → verify
  spend_guard.py          spend cap + shared rate-limit windows (DynamoDB or file ledger)
  template.yaml           AWS SAM stack
  tests/                  pytest: rules, verifier, handler, spend guard, benchmark integrity
scripts/
  generate_benchmark.py   seed-and-mutate dataset generator (--offline | --live)
frontend/                 Vue 3 + Vite + Tailwind v4; responsive down to phone width
docs/                     evaluation, cost controls, design notes, API contract, PRD
```
