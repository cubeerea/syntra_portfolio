# Design notes

## Changes from the PRD

- **No `temperature=0.0`.** Claude Haiku 5.5 rejects any temperature other than the default. Determinism instead comes from strict JSON-schema output and `effort: "low"`.
- **R1 is broader than specified.**
  - It also covers a preventive visit (99381–99397) billed on the same day as a problem visit (99202–99215). Without this, R1 could not catch the PRD's own example of a "preventive + sick visit missing modifier 25".
  - Its minor-procedure list goes beyond the PRD's examples, adding repair codes such as 12001 and 12031 so it matches the codes the dataset uses.
- **R2 uses a per-prefix laterality lookup** rather than checking whether the last character is 1 or 2. It skips finger codes (S61.2 and S61.3), where that character identifies the finger, not the side.
- **R3 skips NCCI pairs** when the column-2 code carries modifier 59, XS, XE, XP or XU.
- **The latency badge names the real host** ("via AWS Lambda" or "via localhost") rather than always saying Lambda.
