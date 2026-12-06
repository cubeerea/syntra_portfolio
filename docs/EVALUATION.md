# Evaluation methodology

## Dataset

25 encounters across 7 outpatient specialties, built by **seed-and-mutate** (`scripts/generate_benchmark.py`):

- **7 golden charts**, fully compliant. These are the clean controls.
- **18 adversarial clones.** Each applies one documented mutation:

  | Mutation | Mutation | Mutation |
  |---|---|---|
  | E/M undercoding | missing modifier 25 | laterality mismatch |
  | NCCI unbundling | negation trap | LCD gap |
  | missing modifier PT | missing psychotherapy time | |

- Every encounter records its `ground_truth.mutation` and `seed_id`, so each label can be traced back to how it was made.
- Each chart also ships a messy, pipe-delimited legacy EHR export, to exercise ingestion and normalisation.

## Scoring

Scoring is per encounter. An encounter counts as **flagged** if it has at least one finding the biller hasn't dismissed.

| Metric | Definition |
|---|---|
| Precision | TP / (TP + FP) |
| Recall | TP / (TP + FN) |
| False-positive rate | FP / (FP + TN), over the 7 clean controls |
| Citation grounding | Share of findings whose quote is verified |

Once a biller dismisses a flag, that decision becomes the label. In production, the biller's adjudication *is* the ground truth.

## Routing

A chart is `AUTO-SUBMIT READY` only if both are true:

- every quote is verified;
- its lowest finding confidence is above the threshold (adjustable from 0.70 to 0.99).

Every other chart is `HITL REVIEW REQUIRED`.

## Dollar impact

Dollar figures use illustrative 2026 Medicare-like rates. They are *not a real fee schedule*.

- **Undercoding:** revenue recovered.
- **Denial or compliance risk:** the billed amount that would be denied or clawed back.

For live LLM findings, the server recomputes undercoding deltas from the fee schedule rather than trusting the model's arithmetic.

## Baseline provenance

The committed `benchmark_25.json` has `"source": "live"`. It was generated on 2026-12-04 by `generate_benchmark.py --live`, in two steps:

1. **Note rewrite.** Claude Sonnet 5.5 rewrote each seeded note into natural clinical prose. The lines carrying each planted error had to survive verbatim; a rewrite that failed this check would fall back to the seed text. All 25 passed.
2. **Real pipeline.** Every chart ran through the actual pipeline: Stage 1 rules, then Claude Haiku 5.5, then the Stage 3 verifier.

The run cost **$0.30**, metered by the in-code spend cap.

Running `--offline` instead writes the hand-authored seeded baseline, and the UI shows a `SEEDED BASELINE` badge. That baseline deliberately includes one false positive with a paraphrased quote. It scores precision 94.7%, recall 100% and false-positive rate 14.3%.
