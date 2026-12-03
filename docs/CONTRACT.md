# Integration Contract (source of truth for all components)

The PRD is in `docs/PRD.txt`. This file pins down every detail the PRD leaves open. If something here conflicts with the PRD, this file wins.

## Constraints
- No ANTHROPIC_API_KEY yet. Everything must build, test and run without one. The generator gets an `--offline` mode (default when no key is set) and a `--live` mode (uses the real Claude API when a key exists).
- No deploying, no git push. Local only.
- Python code must run on Python 3.12 (Lambda) and on the local Python 3.14. Use a venv at `backend/.venv` for local deps (anthropic, pydantic, pytest).
- Models: offline generation uses `claude-sonnet-5-5`; the live audit uses `claude-haiku-5-5`, temperature 0.0, Structured Outputs (`output_config.format` with `type: "json_schema"`). Load the `claude-api` skill to get the exact SDK call shape.
- All data is synthetic. No real PHI.

## benchmark_25.json (frontend/src/data/benchmark_25.json)
```jsonc
{
  "meta": {
    "generated_at": "ISO-8601",
    "source": "seeded" | "live",      // "seeded" = hand-authored LLM findings (offline); "live" = real Haiku output
    "generator_model": "claude-sonnet-5-5" | null,
    "audit_model": "claude-haiku-5-5" | null,
    "fee_schedule_note": "Illustrative 2026 Medicare-like rates, not a real fee schedule"
  },
  "encounters": [ Encounter x 25 ]
}
```
Encounter: exactly the PRD §3.3 schema, plus these additions:
- `date_of_service`: "YYYY-MM-DD"
- `ground_truth.category`: one of `CLEAN`, `EM_UNDERCODING`, `MODIFIER_25_MISSING`, `LATERALITY_MISMATCH`, `LCD_MEDICAL_NECESSITY`, `NCCI_UNBUNDLING`, `NEGATION_TRAP`, `MODIFIER_PT_MISSING`, `PSYCHOTHERAPY_TIME_MISSING`
- `ground_truth.secondary_categories`: [] (used by the Urgent Care case: NCCI_UNBUNDLING + EM_UNDERCODING)
- `ground_truth.mutation`: a short human-readable description of the mutation applied to the golden seed ("" for clean controls)
- `ground_truth.seed_id`: the id of the golden control it was cloned from
- Clean controls: `has_error: false`, `category: "CLEAN"`, `expected_code_fix: null`, `expected_delta_usd: 0`
- Each `cpt_codes[]` line gets an optional `units` (default 1)

Encounter IDs: `ENC-001-CLEAN` … `ENC-025-XXX`, using short suffixes (CLEAN, EM_UNDER, MOD_25, LATERAL, LCD, NCCI, NEGATION, MOD_PT, PSYCH_TIME, NCCI_EM).
Order: the 7 clean controls first (ENC-001..007), then the 18 error cases. The distribution must match PRD §3.2 exactly.

Every encounter's `soap_note` uses these exact section headers, each on its own line: `Subjective:`, `Objective:`, `Assessment/Plan:`. Optional extra sections: `Procedure:`, `Imaging:`.

### AuditFinding (shared by baseline_audit.findings and the live API)
```jsonc
{
  "finding_id": "string",                 // e.g. "R1-ENC-009" or "LLM-ENC-008-0"
  "engine": "RULE_ENGINE" | "LLM_SEMANTIC",
  "rule_id": "R1"|"R2"|"R3"|"R4"|null,    // null for LLM
  "category": <ground_truth category enum, never CLEAN>,
  "severity": "UNDERCODED" | "DENIAL_RISK" | "COMPLIANCE_RISK",
  "code_affected": "99213",
  "recommended_action": "Upgrade CPT 99213 to 99214 (+$112.00)",
  "rationale": "Two sentences max.",
  "verbatim_quote": "exact substring of soap_note",
  "quote_verified": true,
  "dollar_impact": 112.00,                 // ALWAYS positive. UNDERCODED = revenue recovered; DENIAL_RISK/COMPLIANCE_RISK = clawback/denial prevented
  "confidence": 0.96
}
```
`baseline_audit` = `{ "latency_ms": int, "source": "seeded"|"live", "findings": [AuditFinding] }`.

Rule-engine findings get confidence 0.99 and quote_verified=true. The quote is the relevant SOAP span, or the closest relevant line if none exists. For "documentation absent" rules like R4, quote the line that shows the gap (for example the psychotherapy line that has no minutes).

Seeded baseline realism: the seeded LLM findings must not be a perfect oracle. Include exactly:
- 1 false positive on one clean control: LLM_SEMANTIC, confidence ~0.62, paraphrased quote, so `quote_verified=false` after the verifier runs.
- 1 error case with confidence below 0.90 (for example 0.84), so the autonomy slider has something to act on.
- All other quotes verified.
Run the real Stage 1 rule engine and the real Stage 3 verifier over the seeded data. Don't hand-set `quote_verified`.

## Rule engine (backend/audit_core.py: pure Python, no third-party deps)
- `run_rule_engine(encounter: dict) -> list[dict]` (R1–R4 per PRD §4.1)
  - R1 E/M range 99202–99215. Minor procedure set: {17000, 17003, 20610, 11102, 11104, 12001, 12002, 12011, 12031, 12032, 12041, 12042, 10060, 11042}. Flag if both are present and the E/M line lacks modifier "25".
  - R2 laterality per PRD. Code ending in 1 = right, 2 = left, considered at the character position right after the category+subcategory digits. Write a small explicit lookup per prefix (M17.11/M17.12, S52.501A/S52.502A, S61.x, M25.5x1/2) instead of naive "last char". Count laterality words in the SOAP. Flag only when the SOAP is unambiguously one side and the code is the other.
  - R3 NCCI dict: (12031, 12001), (12032, 12002), (43239, 43235) [EGD w/ biopsy bundles diagnostic EGD]. Only include clinically sensible pairs. Add whatever the urgent care case needs (e.g. 12002 + 12032 or a 99xxx-independent pair).
  - R4 per PRD regex.
- `verify_quotes(findings, soap_note) -> findings` (Stage 3): exact substring first, then whitespace-normalised match (collapse runs of whitespace, case-sensitive). If still unverified: `quote_verified=false` and `confidence=min(confidence, 0.65)`.
- `FEE_SCHEDULE` dict lives in `audit_core.py` and is used for dollar impacts.

## Live API (backend/lambda_handler.py)
POST body: `{ "encounter": { ...encounter without ground_truth/baseline_audit... } }`. The server ignores those fields if they're present.
Response 200:
```jsonc
{ "encounter_id": "...", "model": "claude-haiku-5-5", "llm_status": "ok" | "skipped_no_key" | "error",
  "llm_error": null | "message",
  "latency_ms": int, "stage_timings_ms": {"rules": n, "llm": n, "verify": n},
  "findings": [AuditFinding] }
```
- Rule findings and LLM findings are merged. The LLM is told which rule findings already exist so it doesn't duplicate them.
- Errors: 400 bad JSON or missing encounter; 405 for anything other than POST/OPTIONS; 413 if the body is over 64 KB; 429 from the in-memory sliding-window rate limit (20/min); 500 never leaks stack traces.
- CORS: in production the Function URL CORS config sets the headers, so the handler must NOT add CORS headers (duplicate headers break browsers). `backend/local_server.py` (stdlib http.server on :8787) wraps the handler and adds CORS for http://localhost:5173.

## Frontend
- `VITE_AUDIT_API_URL` from env. `frontend/.env.development` = `http://localhost:8787`.
- If the URL is unset or unreachable, show a clear error toast. Never silently fake output.
- Metrics (encounter-level, computed live in JS from data + reviewer state):
  - An encounter is "flagged" if it has ≥1 non-dismissed finding.
  - Truth = ground_truth.has_error. Exception: once the reviewer Dismisses all findings on an encounter, that encounter's flag counts as a reviewer-adjudicated FP. In production, human adjudication is the label.
  - TP = flagged & has_error. FP = flagged & !has_error, plus reviewer-dismissed flags. FN = !flagged & has_error. TN = !flagged & !has_error.
  - Precision = TP/(TP+FP), Recall = TP/(TP+FN), FP rate = FP/(FP+TN) over clean controls, Citation grounding = verified findings / all findings.
  - Net $ = sum of dollar_impact over approved findings.
- Routing: AUTO-SUBMIT READY if (no findings, or min confidence > threshold) AND all quotes verified. Otherwise HITL.
- Header label: "Unofficial proof-of-work · synthetic data, no PHI". If meta.source == "seeded", show a small "SEEDED BASELINE" badge with a tooltip explaining it.
