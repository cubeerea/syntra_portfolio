import audit_core as ac
from conftest import make_encounter

NOTE_PROC = """Subjective:
Patient with actinic keratosis and new rosacea.

Objective:
Scalp papule.

Procedure:
Destruction of premalignant lesion: cryotherapy to 1 actinic keratosis.

Assessment/Plan:
1. Rosacea - start metronidazole gel."""


def rules(enc, rid):
    return [f for f in ac.run_rule_engine(enc) if f["rule_id"] == rid]


# ---------------- R1 ----------------
def test_r1_flags_em_with_minor_procedure_without_25():
    f = rules(make_encounter(NOTE_PROC, ["99213", "17000"]), "R1")
    assert len(f) == 1
    f = f[0]
    assert f["code_affected"] == "99213" and f["category"] == "MODIFIER_25_MISSING"
    assert f["severity"] == "DENIAL_RISK" and f["dollar_impact"] == 98.00
    assert f["confidence"] == 0.99 and f["quote_verified"] is True
    assert f["verbatim_quote"] in NOTE_PROC and "cryotherapy" in f["verbatim_quote"]


def test_r1_passes_when_modifier_25_present():
    assert rules(make_encounter(NOTE_PROC, [("99213", ["25"]), "17000"]), "R1") == []


def test_r1_ignores_em_alone_and_procedure_alone():
    assert rules(make_encounter(NOTE_PROC, ["99214"]), "R1") == []
    assert rules(make_encounter(NOTE_PROC, ["17000", "17003"]), "R1") == []


def test_r1_ignores_non_minor_procedures():
    assert rules(make_encounter(NOTE_PROC, ["99213", "72148", "93306"]), "R1") == []


def test_r1_flags_preventive_plus_problem_em_without_25():
    f = rules(make_encounter(NOTE_PROC, ["99396", "99214"]), "R1")
    assert [x["code_affected"] for x in f] == ["99214"]
    assert f[0]["dollar_impact"] == 210.00
    assert rules(make_encounter(NOTE_PROC, ["99396", ("99214", ["25"])]), "R1") == []


# ---------------- R2 ----------------
def knee(side_text, code):
    note = f"""Subjective:
Presents with {side_text} knee pain for 4 months.

Objective:
{side_text.capitalize()} knee: medial joint line tenderness.

Assessment/Plan:
1. Primary osteoarthritis of the {side_text} knee - injection."""
    return make_encounter(note, ["99213"], [code])


def test_r2_flags_left_note_right_code():
    f = rules(knee("left", "M17.11"), "R2")
    assert len(f) == 1
    assert f[0]["code_affected"] == "M17.11" and "M17.12" in f[0]["recommended_action"]
    assert "left" in f[0]["verbatim_quote"]


def test_r2_flags_right_note_left_code():
    f = rules(knee("right", "M17.12"), "R2")
    assert len(f) == 1 and "M17.11" in f[0]["recommended_action"]


def test_r2_passes_when_sides_match():
    assert rules(knee("left", "M17.12"), "R2") == []
    assert rules(knee("right", "M17.11"), "R2") == []


def test_r2_no_false_hit_on_bilateral_note():
    note = """Subjective:
Bilateral knee pain, worse on stairs.

Objective:
Both knees with crepitus; bilateral knee effusions.

Assessment/Plan:
1. Primary osteoarthritis, bilateral knees."""
    assert rules(make_encounter(note, ["99213"], ["M17.11"]), "R2") == []


def test_r2_no_false_hit_on_ambiguous_note():
    note = """Subjective:
Left knee pain; prior right knee arthroscopy in 2019.

Objective:
Left knee effusion. Right knee: normal exam for comparison.

Assessment/Plan:
1. Osteoarthritis of the knee."""
    assert rules(make_encounter(note, ["99213"], ["M17.11"]), "R2") == []


def test_r2_no_hit_when_side_undocumented_or_word_is_not_anatomic():
    note = """Subjective:
Knee pain. Will call right away if swelling worsens.

Objective:
Knee: crepitus. Short-arm splint applied to the other limb.

Assessment/Plan:
1. Knee osteoarthritis."""
    assert rules(make_encounter(note, ["99213"], ["M17.12"]), "R2") == []


def test_r2_wrist_fracture_and_other_prefixes():
    note = """Subjective:
Fell on outstretched hand. Reports left wrist pain.

Objective:
Left wrist: tenderness over the distal radius.

Assessment/Plan:
1. Closed fracture of the left distal radius."""
    f = rules(make_encounter(note, ["25600"], ["S52.501A"]), "R2")
    assert len(f) == 1 and "S52.502A" in f[0]["recommended_action"]
    assert rules(make_encounter(note, ["25600"], ["S52.502A"]), "R2") == []
    assert len(rules(make_encounter(note, ["99213"], ["M25.531"]), "R2")) == 1  # right wrist pain code
    assert len(rules(make_encounter(note, ["12001"], ["S61.511A"]), "R2")) == 1  # right wrist laceration code


def test_r2_ignores_unspecified_and_unknown_codes():
    assert rules(knee("left", "M17.10"), "R2") == []
    assert rules(knee("left", "S51.811A"), "R2") == []


def test_laterality_lookup_positions():
    assert ac._laterality_spec("M17.11")[0] == "right"
    assert ac._laterality_spec("M17.12")[0] == "left"
    assert ac._laterality_spec("S52.502A")[0] == "left"
    assert ac._laterality_spec("M25.561") == ("right", ["knee"])
    assert ac._laterality_spec("S61.412A") == ("left", ["hand"])
    assert ac._laterality_spec("S61.210A") is None  # finger codes: 6th char is the digit, not the side


# ---------------- R3 ----------------
NOTE_REPAIR = """Subjective:
Laceration.

Objective:
2 cm laceration of forearm.

Procedure:
Intermediate (layered) repair, forearm, 2.0 cm.

Assessment/Plan:
1. Laceration - repaired."""


def test_r3_flags_bundled_pair():
    f = rules(make_encounter(NOTE_REPAIR, ["12031", "12001"]), "R3")
    assert len(f) == 1 and f[0]["code_affected"] == "12001" and f[0]["dollar_impact"] == 95.00
    assert f[0]["severity"] == "COMPLIANCE_RISK" and "repair" in f[0]["verbatim_quote"]


def test_r3_egd_pair_and_reverse_independent():
    f = rules(make_encounter(NOTE_REPAIR, ["43235", "43239"]), "R3")
    assert [x["code_affected"] for x in f] == ["43235"]


def test_r3_passes_single_codes_and_distinct_modifier():
    assert rules(make_encounter(NOTE_REPAIR, ["12031"]), "R3") == []
    assert rules(make_encounter(NOTE_REPAIR, ["12031", ("12001", ["XS"])]), "R3") == []
    assert rules(make_encounter(NOTE_REPAIR, ["12032", "12001"]), "R3") == []  # not a listed pair


# ---------------- R4 ----------------
def psych(line):
    return f"""Subjective:
Depression follow-up.

Objective:
MSE normal.

Assessment/Plan:
{line}
1. MDD - increase sertraline."""


def test_r4_flags_addon_without_minutes():
    note = psych("Psychotherapy: supportive therapy focused on coping skills.")
    f = rules(make_encounter(note, ["99214", "90833"]), "R4")
    assert len(f) == 1 and f[0]["code_affected"] == "90833" and f[0]["dollar_impact"] == 72.00
    assert f[0]["verbatim_quote"] == "Psychotherapy: supportive therapy focused on coping skills."


def test_r4_passes_with_minutes_documented():
    for text in ("22 minutes", "40 min", "16 minutes", "59 minutes"):
        note = psych(f"Psychotherapy: {text} of CBT.")
        assert rules(make_encounter(note, ["99214", "90836"]), "R4") == [], text


def test_r4_rejects_out_of_range_minutes():
    for text in ("10 minutes", "15 min", "60 minutes"):
        note = psych(f"Psychotherapy: {text} of CBT.")
        assert len(rules(make_encounter(note, ["99214", "90833"]), "R4")) == 1, text


def test_r4_only_applies_to_addon_codes():
    note = psych("Psychotherapy: supportive therapy.")
    assert rules(make_encounter(note, ["99214"]), "R4") == []


def test_fee_schedule_matches_prd_example():
    assert ac.FEE_SCHEDULE["99214"] - ac.FEE_SCHEDULE["99213"] == 112.00
