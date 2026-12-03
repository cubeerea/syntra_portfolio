import json
from collections import Counter

import pytest

import audit_core as ac
from conftest import BENCHMARK

RULE_CATEGORIES = {"MODIFIER_25_MISSING", "LATERALITY_MISMATCH", "NCCI_UNBUNDLING", "PSYCHOTHERAPY_TIME_MISSING"}

# PRD 3.2 distribution: (specialty, category) -> count
EXPECTED = {
    ("Primary Care", "CLEAN"): 2, ("Primary Care", "EM_UNDERCODING"): 3, ("Primary Care", "MODIFIER_25_MISSING"): 1,
    ("Orthopedics", "CLEAN"): 1, ("Orthopedics", "LATERALITY_MISMATCH"): 2, ("Orthopedics", "MODIFIER_25_MISSING"): 1,
    ("Orthopedics", "LCD_MEDICAL_NECESSITY"): 1,
    ("Dermatology", "CLEAN"): 1, ("Dermatology", "MODIFIER_25_MISSING"): 2, ("Dermatology", "NCCI_UNBUNDLING"): 1,
    ("Cardiology", "CLEAN"): 1, ("Cardiology", "NEGATION_TRAP"): 1, ("Cardiology", "LCD_MEDICAL_NECESSITY"): 1,
    ("Gastroenterology", "CLEAN"): 1, ("Gastroenterology", "MODIFIER_PT_MISSING"): 1, ("Gastroenterology", "NCCI_UNBUNDLING"): 1,
    ("Urgent Care", "CLEAN"): 1, ("Urgent Care", "NCCI_UNBUNDLING"): 1,
    ("Behavioral Health", "PSYCHOTHERAPY_TIME_MISSING"): 2,
}


@pytest.fixture(scope="module")
def doc():
    return json.loads(BENCHMARK.read_text())


@pytest.fixture(scope="module")
def encounters(doc):
    return doc["encounters"]


def test_meta(doc):
    meta = doc["meta"]
    assert meta["source"] in ("seeded", "live")
    assert set(meta) >= {"generated_at", "source", "generator_model", "audit_model", "fee_schedule_note"}


def test_25_encounters_clean_first_and_ids(encounters):
    assert len(encounters) == 25
    assert [e["ground_truth"]["category"] for e in encounters[:7]] == ["CLEAN"] * 7
    assert all(e["ground_truth"]["has_error"] for e in encounters[7:])
    for i, e in enumerate(encounters, 1):
        assert e["encounter_id"].startswith(f"ENC-{i:03d}-")


def test_prd_distribution(encounters):
    got = Counter((e["specialty"], e["ground_truth"]["category"]) for e in encounters)
    assert dict(got) == EXPECTED
    uc = next(e for e in encounters if e["specialty"] == "Urgent Care" and e["ground_truth"]["has_error"])
    assert uc["ground_truth"]["secondary_categories"] == ["EM_UNDERCODING"]


def test_schema_fields(encounters):
    for e in encounters:
        assert set(e) >= {"encounter_id", "specialty", "date_of_service", "patient_meta", "raw_legacy_ehr_dump",
                          "soap_note", "icd10_codes", "cpt_codes", "ground_truth", "baseline_audit"}
        for h in ("Subjective:", "Objective:", "Assessment/Plan:"):
            assert f"\n{h}\n" in "\n" + e["soap_note"] + "\n" or e["soap_note"].startswith(h + "\n"), (e["encounter_id"], h)
        gt = e["ground_truth"]
        if gt["category"] == "CLEAN":
            assert gt["expected_code_fix"] is None and gt["expected_delta_usd"] == 0 and gt["mutation"] == ""
        else:
            assert gt["mutation"] and gt["expected_code_fix"]
        assert gt["seed_id"].startswith("SEED-")
        for line in e["cpt_codes"]:
            assert line["billed_usd"] == round(ac.fee(line["code"]) * line.get("units", 1), 2)
        assert e["raw_legacy_ehr_dump"].startswith("HDR|") and "MSH|" in e["raw_legacy_ehr_dump"]


def test_every_verified_quote_is_a_substring(encounters):
    for e in encounters:
        for f in e["baseline_audit"]["findings"]:
            if f["quote_verified"]:
                assert f["verbatim_quote"] in e["soap_note"], (e["encounter_id"], f["finding_id"])
            else:
                assert not ac.quote_in_note(f["verbatim_quote"], e["soap_note"])
                assert f["confidence"] <= 0.65


def test_rule_engine_reproduces_stored_rule_findings(encounters):
    for e in encounters:
        stored = [f for f in e["baseline_audit"]["findings"] if f["engine"] == "RULE_ENGINE"]
        fresh = ac.verify_quotes(ac.run_rule_engine(e), e["soap_note"])
        assert fresh == stored, e["encounter_id"]


def test_zero_rule_findings_on_clean_controls(encounters):
    for e in encounters[:7]:
        assert ac.run_rule_engine(e) == [], e["encounter_id"]


def test_rule_detectable_errors_are_caught_by_rules(encounters):
    for e in encounters:
        cat = e["ground_truth"]["category"]
        if cat in RULE_CATEGORIES:
            cats = {f["category"] for f in ac.run_rule_engine(e)}
            assert cat in cats, e["encounter_id"]


def test_dollar_delta_matches_catching_findings(doc, encounters):
    if doc["meta"]["source"] != "seeded":
        pytest.skip("live baselines are model output; dollar parity asserted only for the seeded baseline")
    for e in encounters[7:]:
        gt = e["ground_truth"]
        cats = {gt["category"], *gt["secondary_categories"]}
        catching = [f for f in e["baseline_audit"]["findings"] if f["category"] in cats]
        assert catching, e["encounter_id"]
        assert round(sum(f["dollar_impact"] for f in catching), 2) == gt["expected_delta_usd"], e["encounter_id"]
        assert all(f["dollar_impact"] > 0 for f in catching)


def test_seeded_realism(doc, encounters):
    if doc["meta"]["source"] != "seeded":
        pytest.skip("realism constraints apply to the seeded baseline")
    findings = [(e, f) for e in encounters for f in e["baseline_audit"]["findings"]]
    unverified = [(e, f) for e, f in findings if not f["quote_verified"]]
    assert len(unverified) == 1
    e, f = unverified[0]
    assert e["ground_truth"]["category"] == "CLEAN" and f["engine"] == "LLM_SEMANTIC"
    assert 0.55 <= f["confidence"] <= 0.65
    low = [f for e, f in findings if e["ground_truth"]["has_error"] and f["confidence"] < 0.90]
    assert len(low) == 1 and low[0]["quote_verified"]
    assert sum(1 for e in encounters[:7] if e["baseline_audit"]["findings"]) == 1


def test_findings_conform_to_contract(encounters):
    keys = {"finding_id", "engine", "rule_id", "category", "severity", "code_affected", "recommended_action",
            "rationale", "verbatim_quote", "quote_verified", "dollar_impact", "confidence"}
    for e in encounters:
        assert e["baseline_audit"]["source"] in ("seeded", "live")
        for f in e["baseline_audit"]["findings"]:
            assert set(f) == keys
            assert f["category"] != "CLEAN"
            assert f["severity"] in ("UNDERCODED", "DENIAL_RISK", "COMPLIANCE_RISK")
            assert (f["engine"] == "RULE_ENGINE") == (f["rule_id"] is not None)
            # rationales: at most two sentences
            assert len([s for s in f["rationale"].split(". ") if s.strip()]) <= 2, f["finding_id"]


def test_generator_is_deterministic_and_matches_disk(doc):
    import generate_benchmark as gb

    if doc["meta"]["source"] != "seeded":
        pytest.skip("only the offline build is reproducible")
    rebuilt = gb.run_offline(gb.build_encounters())
    assert rebuilt == doc["encounters"]
