import audit_core as ac

NOTE = """Subjective:
62-year-old female presents for follow-up.

Assessment/Plan:
1. Type 2 DM with hyperglycemia, uncontrolled, A1c 8.9% - add empagliflozin 10 mg PO daily.
2. Essential hypertension - increase lisinopril to 20 mg PO daily."""


def finding(quote, conf=0.95):
    return {"finding_id": "x", "verbatim_quote": quote, "confidence": conf, "quote_verified": False}


def test_exact_match_verified_and_confidence_untouched():
    [f] = ac.verify_quotes([finding("2. Essential hypertension - increase lisinopril to 20 mg PO daily.")], NOTE)
    assert f["quote_verified"] is True and f["confidence"] == 0.95


def test_whitespace_drift_still_verified():
    drifted = "1. Type 2 DM  with hyperglycemia,\n uncontrolled, A1c 8.9%  -  add empagliflozin 10 mg PO daily."
    [f] = ac.verify_quotes([finding(drifted)], NOTE)
    assert f["quote_verified"] is True and f["confidence"] == 0.95


def test_multi_line_span_with_newline_collapsed():
    span = "add empagliflozin 10 mg PO daily. 2. Essential hypertension"
    [f] = ac.verify_quotes([finding(span)], NOTE)
    assert f["quote_verified"] is True


def test_paraphrase_unverified_and_capped():
    [f] = ac.verify_quotes([finding("Diabetes is uncontrolled so Jardiance was started.", 0.97)], NOTE)
    assert f["quote_verified"] is False and f["confidence"] == 0.65


def test_cap_never_raises_low_confidence():
    [f] = ac.verify_quotes([finding("not in the note", 0.40)], NOTE)
    assert f["quote_verified"] is False and f["confidence"] == 0.40


def test_case_sensitive_and_empty_quote():
    [a, b] = ac.verify_quotes([finding("ESSENTIAL HYPERTENSION"), finding("")], NOTE)
    assert a["quote_verified"] is False and b["quote_verified"] is False


def test_verifier_does_not_mutate_input():
    src = finding("nope", 0.9)
    ac.verify_quotes([src], NOTE)
    assert src["confidence"] == 0.9 and src["quote_verified"] is False
