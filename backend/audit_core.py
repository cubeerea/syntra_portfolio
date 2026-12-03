"""Deterministic core of the pre-bill audit pipeline (pure stdlib).

Stage 1: rule engine (R1-R4) that runs before any LLM call.
Stage 3: anti-hallucination span verifier for every finding's verbatim_quote.

Also holds FEE_SCHEDULE, the single source of truth for dollar impacts. The
rates are illustrative 2026 Medicare-like numbers, NOT a real fee schedule.
"""

from __future__ import annotations

import re
from typing import Iterable

# ---------------------------------------------------------------------------
# Fee schedule (illustrative, internally consistent; 99213 -> 99214 = +$112.00)
# ---------------------------------------------------------------------------
FEE_SCHEDULE: dict[str, float] = {
    # E/M office/outpatient, new patient
    "99202": 75.00, "99203": 115.00, "99204": 172.00, "99205": 228.00,
    # E/M office/outpatient, established patient
    "99211": 25.00, "99212": 58.00, "99213": 98.00, "99214": 210.00, "99215": 295.00,
    # Preventive medicine, established patient
    "99395": 150.00, "99396": 165.00, "99397": 175.00,
    # Integumentary
    "11402": 152.00, "11102": 95.00, "11104": 120.00,
    "12001": 95.00, "12002": 110.00, "12031": 175.00, "12032": 230.00,
    "17000": 72.00, "17003": 8.00,
    # Musculoskeletal
    "20610": 68.00, "25600": 260.00,
    # Radiology
    "72148": 230.00, "73110": 38.00, "73562": 40.00,
    # Digestive
    "43235": 230.00, "43239": 260.00, "45378": 360.00, "45385": 480.00,
    # Cardiology
    "93000": 17.00, "93306": 215.00,
    # Psychiatry add-on psychotherapy
    "90833": 72.00, "90836": 95.00,
    # Drugs
    "J3301": 1.80,  # triamcinolone acetonide, per 10 mg
}

# Medicare beneficiary coinsurance for a screening colonoscopy that becomes
# therapeutic (CY2026 phase-down under the Consolidated Appropriations Act).
SCREENING_CONVERSION_COINSURANCE_2026 = 0.15

EM_CODES = {str(c) for c in range(99202, 99216) if c not in (99206, 99207, 99208, 99209, 99210)}
PREVENTIVE_EM_CODES = {str(c) for c in range(99381, 99388)} | {str(c) for c in range(99391, 99398)}
MINOR_PROCEDURE_CODES = {
    "17000", "17003", "20610", "11102", "11104", "12001", "12002", "12011",
    "12031", "12032", "12041", "12042", "10060", "11042",
}

# NCCI column-1 / column-2 pairs (column-2 is bundled into column-1 on the same site).
NCCI_PAIRS: dict[tuple[str, str], tuple[str, str]] = {
    # (column-1, column-2): (why, regex locating the documentation line to quote)
    ("12031", "12001"): ("Simple repair 12001 is a component of intermediate repair 12031 on the same wound.", r"repair"),
    ("12032", "12002"): ("Simple repair 12002 is a component of intermediate repair 12032 on the same wound.", r"repair"),
    ("43239", "43235"): ("Diagnostic EGD 43235 is included in EGD with biopsy 43239.", r"\bEGD\b.*biops|biops.*\bEGD\b|^EGD"),
    ("45385", "45378"): ("Diagnostic colonoscopy 45378 is included in colonoscopy with snare polypectomy 45385.", r"colonoscopy"),
}

PSYCHOTHERAPY_ADDON_CODES = {"90833", "90836", "90838"}
PSYCH_TIME_RE = re.compile(r"\b(1[6-9]|[2-5][0-9])\s*(min|minutes)\b", re.IGNORECASE)

RULE_CONFIDENCE = 0.99
UNVERIFIED_CONFIDENCE_CAP = 0.65


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def fee(code: str) -> float:
    return FEE_SCHEDULE.get(str(code), 0.0)


def money(x: float) -> str:
    return f"${x:,.2f}"


def _lines(encounter: dict) -> list[dict]:
    return list(encounter.get("cpt_codes") or [])


def line_amount(line: dict) -> float:
    return round(float(line.get("billed_usd") or 0.0), 2)


def claim_total(encounter: dict) -> float:
    return round(sum(line_amount(l) for l in _lines(encounter)), 2)


def _codes(encounter: dict) -> set[str]:
    return {str(l.get("code")) for l in _lines(encounter)}


def _note(encounter: dict) -> str:
    return encounter.get("soap_note") or ""


def _enc_id(encounter: dict) -> str:
    m = re.match(r"(ENC-\d+)", encounter.get("encounter_id") or "")
    return m.group(1) if m else (encounter.get("encounter_id") or "ENC")


def section_lines(note: str, header: str) -> list[str]:
    """Non-empty lines of a SOAP section (header line excluded)."""
    out: list[str] = []
    inside = False
    for raw in note.splitlines():
        line = raw.strip()
        if re.match(r"^(Subjective|Objective|Assessment/Plan|Procedure|Imaging):", line):
            inside = line.startswith(header + ":")
            rest = line[len(header) + 1:].strip() if inside else ""
            if rest:
                out.append(rest)
            continue
        if inside and line:
            out.append(line)
    return out


def first_line_matching(note: str, pattern: str, flags: int = re.IGNORECASE) -> str | None:
    rx = re.compile(pattern, flags)
    for raw in note.splitlines():
        line = raw.strip()
        if line and rx.search(line):
            return line
    return None


def _fallback_quote(note: str) -> str:
    for header in ("Procedure", "Assessment/Plan", "Subjective"):
        lines = section_lines(note, header)
        if lines:
            return lines[0]
    return note.strip().splitlines()[0] if note.strip() else ""


def _finding(encounter: dict, rule_id: str, category: str, severity: str, code: str,
             action: str, rationale: str, quote: str, dollars: float) -> dict:
    return {
        "finding_id": f"{rule_id}-{_enc_id(encounter)}",
        "engine": "RULE_ENGINE",
        "rule_id": rule_id,
        "category": category,
        "severity": severity,
        "code_affected": code,
        "recommended_action": action,
        "rationale": rationale,
        "verbatim_quote": quote,
        "quote_verified": True,
        "dollar_impact": round(abs(dollars), 2),
        "confidence": RULE_CONFIDENCE,
    }


# ---------------------------------------------------------------------------
# R1 - Modifier 25 on a same-day E/M
# ---------------------------------------------------------------------------
_PROC_KEYWORDS = {
    "17000": r"destruction|cryotherapy", "17003": r"destruction|cryotherapy", "20610": r"injection|aspiration",
    "11102": r"biopsy", "11104": r"biopsy", "10060": r"incision and drainage|I&D", "11042": r"debridement",
}


def _procedure_quote(note: str, procs: list[str]) -> str:
    proc_lines = section_lines(note, "Procedure")
    for code in sorted(procs, key=lambda c: c.startswith("12")):  # repairs last: quote the lesion work first
        rx = _PROC_KEYWORDS.get(code, r"repair|closure" if code.startswith("12") else code)
        hit = next((l for l in proc_lines if re.search(rx, l, re.IGNORECASE)), None)
        if hit:
            return hit
    return (proc_lines or [None])[0] or _fallback_quote(note)


def rule_r1_modifier_25(encounter: dict) -> list[dict]:
    lines = _lines(encounter)
    codes = _codes(encounter)
    procs = sorted(codes & MINOR_PROCEDURE_CODES)
    preventive = sorted(codes & PREVENTIVE_EM_CODES)
    if not procs and not preventive:
        return []
    out = []
    note = _note(encounter)
    for line in lines:
        code = str(line.get("code"))
        if code not in EM_CODES:
            continue
        if "25" in [str(m) for m in (line.get("modifiers") or [])]:
            continue
        amount = line_amount(line)
        if procs:
            trigger = ", ".join(procs)
            rationale = (f"E/M {code} is billed on the same date as minor procedure {trigger} without modifier 25. "
                         "Without it the E/M is bundled into the procedure's global payment and denied.")
            quote = _procedure_quote(note, procs)
        else:
            trigger = ", ".join(preventive)
            rationale = (f"Problem-oriented E/M {code} is billed with preventive visit {trigger} without modifier 25. "
                         "Payers deny the problem-oriented E/M unless it is marked significant and separately identifiable.")
            quote = (section_lines(note, "Assessment/Plan") or [None])[0] or _fallback_quote(note)
        out.append(_finding(
            encounter, "R1", "MODIFIER_25_MISSING", "DENIAL_RISK", code,
            f"Append modifier 25 to E/M {code} ({money(amount)} denial prevented)",
            rationale, quote, amount,
        ))
    return out


# ---------------------------------------------------------------------------
# R2 - ICD-10 laterality vs SOAP text
# ---------------------------------------------------------------------------
# Explicit lookup: (code regex with a single laterality capture group, body-site keywords).
# The captured character sits right after the category+subcategory digits.
_M25_SITES = {
    "1": ["shoulder"], "2": ["elbow"], "3": ["wrist"], "4": ["hand"],
    "5": ["hip"], "6": ["knee"], "7": ["ankle", "foot"],
}
_S61_SITES = {"0": ["thumb"], "1": ["thumb"], "4": ["hand"], "5": ["wrist"]}


def _laterality_spec(code: str) -> tuple[str, list[str]] | None:
    """Return (side, site_keywords) for a lateralised ICD-10 code we know about."""
    code = code.upper().strip()
    m = re.match(r"^M17\.1([0-2])$", code)  # unilateral primary OA of knee
    if m:
        return _side(m.group(1)), ["knee"]
    m = re.match(r"^S52\.\d\d([0-29])[A-Z]?$", code)  # fracture of forearm (radius/ulna)
    if m:
        return _side(m.group(1)), ["wrist", "radius", "forearm", "ulna"]
    m = re.match(r"^S61\.([0145])\d([0-29])[A-Z]?$", code)  # open wound of thumb/hand/wrist
    if m:
        return _side(m.group(2)), _S61_SITES[m.group(1)]
    m = re.match(r"^M25\.5([1-7])([0-29])$", code)  # joint pain
    if m:
        return _side(m.group(2)), _M25_SITES[m.group(1)]
    return None


def _side(ch: str) -> str:
    return {"1": "right", "2": "left"}.get(ch, "unspecified")


_SIDE_WORD_RE = re.compile(r"\b(left|right|lt|rt|bilateral|bilaterally|both)\b", re.IGNORECASE)


def _sentence_at(note: str, line_start: int, line_end: int, pos: int) -> str:
    """The sentence (within one line) that contains character offset `pos`."""
    line = note[line_start:line_end]
    rel = pos - line_start
    starts = [0] + [m.end() for m in re.finditer(r"[.;]\s+(?=[A-Z0-9])", line)]
    begin = max(x for x in starts if x <= rel)
    nxt = re.search(r"[.;](\s+(?=[A-Z0-9])|\s*$)", line[rel:])
    end = rel + nxt.end() if nxt else len(line)
    return line[begin:end].strip().rstrip(";").strip()


def _site_side_counts(note: str, sites: list[str]) -> tuple[int, int, int, str | None, str | None]:
    """Count left/right/bilateral mentions within a short window of each site keyword."""
    low = note.lower()
    left = right = bilat = 0
    left_line = right_line = None
    site_re = re.compile(r"\b(" + "|".join(re.escape(s) for s in sites) + r")s?\b")
    for m in site_re.finditer(low):
        # window: up to 40 chars before / 15 after the site word, clipped to the current
        # line and clause, and widened to whole words (so "short-arm" never yields "rt").
        line_start = low.rfind("\n", 0, m.start()) + 1
        line_end = low.find("\n", m.end())
        line_end = len(low) if line_end == -1 else line_end
        start = max(line_start, m.start() - 40)
        end = min(line_end, m.end() + 15)
        while start > line_start and low[start - 1].isalnum():
            start -= 1
        while end < line_end and low[end].isalnum():
            end += 1
        before = re.split(r"[.;:]\s", low[start:m.start()])[-1]
        after = re.split(r"[.;:]\s", low[m.start():end])[0]
        window = before + after
        for w in _SIDE_WORD_RE.findall(window):
            w = w.lower()
            line = _sentence_at(note, line_start, line_end, m.start())
            if w in ("left", "lt"):
                left += 1
                left_line = left_line or line
            elif w in ("right", "rt"):
                right += 1
                right_line = right_line or line
            else:
                bilat += 1
    return left, right, bilat, left_line, right_line


def rule_r2_laterality(encounter: dict) -> list[dict]:
    out = []
    note = _note(encounter)
    seen: set[str] = set()
    for code in encounter.get("icd10_codes") or []:
        spec = _laterality_spec(str(code))
        if not spec or code in seen:
            continue
        seen.add(code)
        coded_side, sites = spec
        if coded_side not in ("left", "right"):
            continue
        left, right, bilat, left_line, right_line = _site_side_counts(note, sites)
        if bilat or (left and right) or (not left and not right):
            continue  # ambiguous or undocumented -> never guess
        doc_side = "left" if left else "right"
        if doc_side == coded_side:
            continue
        quote = left_line if doc_side == "left" else right_line
        fixed = _flip_laterality(str(code))
        amount = claim_total(encounter)
        out.append(_finding(
            encounter, "R2", "LATERALITY_MISMATCH", "DENIAL_RISK", str(code),
            f"Correct ICD-10 {code} ({coded_side}) to {fixed} ({doc_side}) ({money(amount)} claim denial prevented)",
            f"The note documents the {doc_side} {sites[0]} only, but {code} encodes the {coded_side} side. "
            "A diagnosis whose laterality contradicts the documentation and procedure modifiers will be rejected and invites audit exposure.",
            quote or _fallback_quote(note), amount,
        ))
    return out


def _flip_laterality(code: str) -> str:
    code = code.upper()
    for rx in (r"^(M17\.1)([12])$", r"^(S52\.\d\d)([12])([A-Z]?)$",
               r"^(S61\.[0145]\d)([12])([A-Z]?)$", r"^(M25\.5[1-7])([12])$"):
        m = re.match(rx, code)
        if m:
            flipped = "2" if m.group(2) == "1" else "1"
            tail = m.group(3) if m.lastindex and m.lastindex >= 3 else ""
            return m.group(1) + flipped + tail
    return code


# ---------------------------------------------------------------------------
# R3 - NCCI column-1 / column-2 pairs
# ---------------------------------------------------------------------------
def rule_r3_ncci(encounter: dict) -> list[dict]:
    out = []
    codes = _codes(encounter)
    note = _note(encounter)
    lines = _lines(encounter)
    for (col1, col2), (why, quote_rx) in NCCI_PAIRS.items():
        if col1 in codes and col2 in codes:
            col2_lines = [l for l in lines if str(l.get("code")) == col2]
            mods = {str(m) for l in col2_lines for m in (l.get("modifiers") or [])}
            if mods & {"59", "XS", "XE", "XP", "XU"}:
                continue  # distinct-procedure modifier present -> edit bypassed intentionally
            amount = round(sum(line_amount(l) for l in col2_lines), 2)
            quote = (next((l for l in section_lines(note, "Procedure") if re.search(quote_rx, l)), None)
                     or first_line_matching(note, quote_rx) or _fallback_quote(note))
            out.append(_finding(
                encounter, "R3", "NCCI_UNBUNDLING", "COMPLIANCE_RISK", col2,
                f"Remove CPT {col2}; bundled into {col1} ({money(amount)} clawback prevented)",
                f"{why} Billing both is an NCCI unbundling overpayment subject to recoupment.",
                quote, amount,
            ))
    return out


# ---------------------------------------------------------------------------
# R4 - Psychotherapy add-on time gate
# ---------------------------------------------------------------------------
def rule_r4_psychotherapy_time(encounter: dict) -> list[dict]:
    note = _note(encounter)
    out = []
    for line in _lines(encounter):
        code = str(line.get("code"))
        if code not in PSYCHOTHERAPY_ADDON_CODES:
            continue
        if PSYCH_TIME_RE.search(note):
            continue
        amount = line_amount(line)
        quote = first_line_matching(note, r"psychotherap") or _fallback_quote(note)
        out.append(_finding(
            encounter, "R4", "PSYCHOTHERAPY_TIME_MISSING", "COMPLIANCE_RISK", code,
            f"Remove add-on {code} or document face-to-face psychotherapy minutes ({money(amount)} clawback prevented)",
            f"Add-on {code} is time-based and requires psychotherapy minutes documented separately from the E/M. "
            "The note describes psychotherapy but records no duration.",
            quote, amount,
        ))
    return out


RULES = (rule_r1_modifier_25, rule_r2_laterality, rule_r3_ncci, rule_r4_psychotherapy_time)


def run_rule_engine(encounter: dict) -> list[dict]:
    findings: list[dict] = []
    for rule in RULES:
        findings.extend(rule(encounter))
    return findings


# ---------------------------------------------------------------------------
# Stage 3 - span verifier
# ---------------------------------------------------------------------------
_WS_RE = re.compile(r"\s+")


def _collapse(s: str) -> str:
    return _WS_RE.sub(" ", s).strip()


def quote_in_note(quote: str, soap_note: str) -> bool:
    if not quote:
        return False
    if quote in soap_note:
        return True
    q = _collapse(quote)
    return bool(q) and q in _collapse(soap_note)


def verify_quotes(findings: Iterable[dict], soap_note: str) -> list[dict]:
    """Exact substring, then whitespace-normalised (case-sensitive). Else cap confidence at 0.65."""
    out = []
    for f in findings:
        f = dict(f)
        ok = quote_in_note(f.get("verbatim_quote") or "", soap_note or "")
        f["quote_verified"] = ok
        if not ok:
            f["confidence"] = round(min(float(f.get("confidence") or 0.0), UNVERIFIED_CONFIDENCE_CAP), 2)
        out.append(f)
    return out
