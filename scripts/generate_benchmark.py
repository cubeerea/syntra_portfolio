#!/usr/bin/env python3
"""Seed-and-mutate generator for the 25-encounter pre-bill audit benchmark.

    python scripts/generate_benchmark.py              # --offline unless ANTHROPIC_API_KEY is set
    python scripts/generate_benchmark.py --offline    # seeded LLM findings, no API calls
    python scripts/generate_benchmark.py --live       # Sonnet rewrite + real Haiku pipeline
    python scripts/generate_benchmark.py --live --skip-rewrite

Pipeline
  1. Seven golden SOAP notes (one per specialty), each clinically compliant and coded correctly.
     Orthopedics also carries two golden *scenario fragments* (distal radius fracture, lumbar MRI)
     because one knee note cannot express wrist-laterality or spine-imaging errors.
  2. Explicit mutation functions (below, each documented) clone a seed and inject one error.
  3. Stage 1 rules (backend/audit_core.py) run for real on every encounter; seeded LLM findings
     (offline) or real Haiku output (live) are merged; the Stage 3 verifier runs for real.
  4. raw_legacy_ehr_dump is rendered *from the final note* so it always matches the mutation.

All data is synthetic. No PHI.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import random
import re
import sys
import textwrap
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import audit_core  # noqa: E402  (pure stdlib)
import spend_guard  # noqa: E402  (pure stdlib; budget ledger shared with the API)
from audit_core import FEE_SCHEDULE, fee  # noqa: E402

OUT_PATH = ROOT / "frontend" / "src" / "data" / "benchmark_25.json"
GENERATOR_MODEL = "claude-sonnet-5-5"
AUDIT_MODEL = "claude-haiku-5-5"

CPT_DESC = {
    "99202": "Office/outpatient visit, new patient, straightforward MDM",
    "99204": "Office/outpatient visit, new patient, moderate MDM",
    "99213": "Office/outpatient visit, established patient, low MDM",
    "99214": "Office/outpatient visit, established patient, moderate MDM",
    "99396": "Periodic preventive medicine visit, established patient, age 40-64",
    "73562": "Radiologic exam, knee; 3 views",
    "20610": "Arthrocentesis, aspiration and/or injection, major joint or bursa; without ultrasound guidance",
    "J3301": "Injection, triamcinolone acetonide, not otherwise specified, 10 mg",
    "25600": "Closed treatment of distal radial fracture; without manipulation",
    "73110": "Radiologic exam, wrist; complete, minimum of 3 views",
    "72148": "MRI, spinal canal and contents, lumbar; without contrast material",
    "11402": "Excision, benign lesion incl. margins, trunk/arms/legs; excised diameter 1.1-2.0 cm",
    "12001": "Simple repair, superficial wounds of scalp/neck/axillae/external genitalia/trunk/extremities; 2.5 cm or less",
    "12002": "Simple repair, superficial wounds of scalp/neck/axillae/external genitalia/trunk/extremities; 2.6-7.5 cm",
    "12031": "Repair, intermediate, wounds of scalp/axillae/trunk/extremities; 2.5 cm or less",
    "12032": "Repair, intermediate, wounds of scalp/axillae/trunk/extremities; 2.6-7.5 cm",
    "17000": "Destruction, premalignant lesion (e.g., actinic keratosis); first lesion",
    "17003": "Destruction, premalignant lesions; second through 14 lesions, each",
    "93000": "Electrocardiogram, routine, at least 12 leads; with interpretation and report",
    "93306": "Echocardiography, transthoracic, complete, with spectral and color flow Doppler",
    "43235": "Esophagogastroduodenoscopy, flexible, transoral; diagnostic",
    "43239": "Esophagogastroduodenoscopy, flexible, transoral; with biopsy, single or multiple",
    "45385": "Colonoscopy, flexible; with removal of tumor(s), polyp(s), or other lesion(s) by snare technique",
    "90833": "Psychotherapy, 30 minutes with patient, performed with an E/M service (add-on)",
    "90836": "Psychotherapy, 45 minutes with patient, performed with an E/M service (add-on)",
}


def cpt(code: str, modifiers: list[str] | None = None, units: int = 1) -> dict:
    return {
        "code": code,
        "description": CPT_DESC[code],
        "modifiers": list(modifiers or []),
        "units": units,
        "billed_usd": round(fee(code) * units, 2),
    }


# ===========================================================================
# 1. GOLDEN SEEDS  ({age} and {sex} are filled per patient)
# ===========================================================================
SEED_PC_NOTE = """Subjective:
{age}-year-old {sex}, established patient, presents for 3-month follow-up of type 2 diabetes mellitus and essential hypertension. Reports home fasting glucose readings of 160-210 mg/dL despite consistent adherence to metformin 1000 mg BID; endorses polyuria and nocturia x2. Home BP log averages 148/92. Denies chest pain, dyspnea, vision change, foot ulcers, or hypoglycemic episodes. Diet has worsened since a job change; walks 2 days per week.
Medications: metformin 1000 mg PO BID, lisinopril 10 mg PO daily, atorvastatin 40 mg PO nightly.
Allergies: NKDA.

Objective:
Vitals: BP 152/94 (repeat 148/90), HR 78, RR 14, Temp 98.4 F, SpO2 98% RA, Wt 92.1 kg, BMI 33.8.
General: well-appearing, no acute distress.
CV: regular rate and rhythm, no murmurs. Lungs: clear to auscultation.
Extremities: no edema; monofilament sensation intact in both feet; dorsalis pedis pulses 2+.
Labs drawn 09/29/2026, reviewed today: HbA1c {a1c}% (prior {prior_a1c}% in 06/2026), fasting glucose 186 mg/dL, creatinine 0.9 mg/dL, eGFR 82, urine albumin-to-creatinine ratio 18 mg/g, LDL 88 mg/dL, potassium 4.4 mmol/L.

Assessment/Plan:
1. Type 2 DM with hyperglycemia, uncontrolled, A1c {a1c}% - {dm_plan}
2. Essential hypertension, above goal on home and office readings - increase lisinopril to 20 mg PO daily. BMP in 2 weeks to recheck potassium and creatinine.
3. Hyperlipidemia, LDL at goal on atorvastatin 40 mg - continue.
Diabetic retinal exam overdue; ophthalmology referral placed. Return in 3 months with repeat A1c."""

PC_DM_PLANS = {
    "jardiance": "add empagliflozin (Jardiance) 10 mg PO daily; continue metformin 1000 mg BID. Counseled on genital mycotic infection risk and hydration.",
    "semaglutide": "add semaglutide 0.25 mg SC weekly x 4 weeks, then 0.5 mg weekly; continue metformin 1000 mg BID. Counseled on nausea and pancreatitis warning signs.",
}

SEED_ORTHO_NOTE = """Subjective:
{age}-year-old {sex}, established patient (previously seen for trochanteric bursitis), presents with a new complaint of left knee pain for 4 months. Pain is medial, 7/10, worse with stairs and after prolonged standing, with morning stiffness under 20 minutes. Has done a home quadriceps-strengthening program for 8 weeks and taken naproxen 500 mg BID with partial relief. No locking, giving way, fever, or trauma. No prior injections.

Objective:
Vitals: BP 134/82, HR 72, BMI 31.2.
Left knee: small effusion, medial joint line tenderness, patellofemoral crepitus, ROM 5-115 degrees, stable to varus and valgus stress, negative Lachman and McMurray tests. Distal neurovascular exam intact.

Imaging:
Left knee X-ray, 3 views (weight-bearing AP, lateral, sunrise), ordered and interpreted today: moderate medial compartment joint space narrowing with marginal osteophytes and subchondral sclerosis, Kellgren-Lawrence grade 3; no fracture or loose body.

Procedure:
Left knee intra-articular corticosteroid injection: after verbal and written consent and time-out, the left knee was prepped with chlorhexidine and 40 mg triamcinolone acetonide with 4 mL 1% lidocaine was injected via a superolateral approach without ultrasound guidance. Tolerated well; no complications.

Assessment/Plan:
1. Primary osteoarthritis of the left knee, Kellgren-Lawrence grade 3 - new diagnosis; corticosteroid injection performed as above; formal physical therapy referral for quadriceps strengthening.
2. Stop oral naproxen given age and blood pressure; start diclofenac 1% gel 4 g topically QID. Discussed hyaluronic acid and arthroplasty referral if conservative care fails.
3. Return in 3 months, sooner for fever, redness, or increasing effusion."""

# Golden ortho scenario fragment A: distal radius fracture (correct code S52.502A).
ORTHO_WRIST_NOTE = """Subjective:
{age}-year-old {sex}, established patient, presents 4 days after a fall on an outstretched left hand on an icy sidewalk. Seen at urgent care, where a sugar-tong splint was applied and X-rays showed a distal radius fracture. Reports left wrist pain 5/10, controlled with acetaminophen. No numbness, tingling, or prior wrist injury. Left-hand dominant.

Objective:
Vitals: BP 128/76, HR 80.
Left wrist: splint removed for exam; moderate dorsal swelling and tenderness over the distal radius, no snuffbox or distal ulnar tenderness. Skin intact. Median, ulnar, and radial nerve sensation intact; capillary refill under 2 seconds.

Imaging:
Left wrist X-ray, 3 views, obtained and interpreted today: nondisplaced extra-articular fracture of the distal radial metaphysis; radial height preserved, radial inclination 22 degrees, neutral volar tilt; distal radioulnar joint congruent.

Procedure:
Closed treatment of left distal radius fracture without manipulation: well-padded short-arm fiberglass cast applied with the wrist in neutral; post-cast neurovascular check intact.

Assessment/Plan:
1. Nondisplaced closed fracture of the left distal radius, initial encounter - nonoperative management in a short-arm cast for 4-6 weeks; repeat X-rays at 1 and 3 weeks to confirm maintained alignment.
2. Fragility-pattern fracture at age {age} - DEXA scan ordered; fall-prevention counseling provided.
3. Acetaminophen 1 g PO q8h PRN; elevate, keep cast dry, return immediately for numbness or color change."""

# Golden ortho scenario fragment B: lumbar MRI with documented failed conservative therapy.
ORTHO_LUMBAR_NOTE = """Subjective:
{age}-year-old {sex}, established patient, presents with low back pain for 9 weeks after lifting boxes while moving. Pain is axial, 6/10, worse with bending, with intermittent buttock radiation but none below the knee. Completed 6 weeks of supervised physical therapy and scheduled naproxen 500 mg BID for 6 weeks without meaningful improvement. Denies leg weakness, numbness, saddle anesthesia, bowel or bladder dysfunction, fever, weight loss, or history of cancer.

Objective:
Vitals: BP 126/80, HR 70, Temp 98.2 F.
Lumbar spine: paraspinal tenderness and spasm L3-L5; flexion limited to 60 degrees by pain. Straight-leg raise negative on both sides. Strength 5/5 throughout both lower extremities; patellar and Achilles reflexes 2+ and symmetric; sensation intact to light touch L2-S1.

Imaging:
MRI lumbar spine without contrast performed in-office today: mild degenerative disc desiccation at L4-L5 and L5-S1 with a small central protrusion at L4-L5; no canal or foraminal stenosis; no fracture or marrow signal abnormality.

Assessment/Plan:
1. Persistent mechanical low back pain without radiculopathy, failed 6 weeks of PT and NSAIDs - MRI reviewed with patient; continue home exercise program; refer to physiatry for consideration of medial branch blocks.
2. Return in 6 weeks; sooner for weakness, numbness, or bowel or bladder change."""

SEED_DERM_NOTE = """Subjective:
{age}-year-old {sex}, established patient, presents with (1) a tender, enlarging cyst on the upper back present for 2 years, now intermittently draining malodorous material; (2) rough, scaly spots on the scalp; and (3) persistent facial redness with papules for 6 months that has not improved with OTC hydrocortisone. Significant lifetime sun exposure; no personal history of skin cancer.
Medications: none. Allergies: sulfa (rash).

Objective:
Upper mid back: 1.3 cm mobile subcutaneous nodule with central punctum; no fluctuance or surrounding erythema.
Scalp, vertex: one 6 mm erythematous, gritty, adherent scaly papule consistent with actinic keratosis.
Face: centrofacial erythema with scattered inflammatory papules and pustules on the cheeks and nose, telangiectasias; no comedones.

Procedure:
1. Excision, epidermal inclusion cyst, upper back: after informed consent and local anesthesia with 1% lidocaine with epinephrine, an elliptical excision was performed; excised diameter including margins 1.8 cm. Cyst removed intact and sent for pathology.
2. Intermediate (layered) repair, upper back: deep dermal closure with 4-0 Vicryl and epidermal closure with 4-0 nylon; final repair length 2.4 cm.
3. Destruction of premalignant lesion: liquid nitrogen cryotherapy, 2 freeze-thaw cycles, to 1 actinic keratosis of the scalp vertex.

Assessment/Plan:
1. Papulopustular rosacea, untreated - start metronidazole 0.75% gel BID and doxycycline 40 mg modified-release PO daily; counseled on triggers and daily sunscreen. Recheck in 8 weeks.
2. Epidermal inclusion cyst, upper back, symptomatic - excised with intermediate repair as above; wound care reviewed; suture removal in 12-14 days.
3. Actinic keratosis, scalp - treated with cryotherapy; full-body skin exam at next visit."""

SEED_CARDIO_NOTE = """Subjective:
{age}-year-old {sex}, established patient with hypertension and hyperlipidemia, presents with 6 weeks of progressive exertional dyspnea, now after one flight of stairs, and one episode of near-syncope while carrying groceries 2 weeks ago. Denies chest pain, orthopnea, PND, or palpitations. No prior echocardiogram.
Medications: amlodipine 10 mg PO daily, rosuvastatin 20 mg PO daily, aspirin 81 mg PO daily.

Objective:
Vitals: BP 142/78, HR 74 regular, RR 16, SpO2 97% RA, Wt 84.0 kg.
CV: harsh grade 3/6 crescendo-decrescendo systolic murmur at the upper sternal border radiating to both carotids; soft single S2; no S3. Carotid upstrokes delayed. Lungs clear. No JVD or peripheral edema.
ECG (12-lead, performed and interpreted today): normal sinus rhythm 72 bpm, left ventricular hypertrophy by voltage criteria with secondary repolarization changes; no acute ST changes.

Imaging:
Transthoracic echocardiogram, complete with spectral and color Doppler, performed today: calcified trileaflet aortic valve, peak velocity 4.2 m/s, mean gradient 44 mmHg, aortic valve area 0.8 cm2 (severe aortic stenosis); LVEF 60%; concentric LVH; normal RV function.

Assessment/Plan:
1. Severe symptomatic aortic stenosis (exertional dyspnea, near-syncope), new diagnosis - referred to the structural heart team for TAVR versus SAVR evaluation; coronary CTA ordered for procedural planning. Avoid strenuous exertion; reviewed warning symptoms that warrant calling 911.
2. Essential hypertension - continue amlodipine 10 mg; avoid aggressive afterload reduction pending valve intervention.
3. Hyperlipidemia - continue rosuvastatin 20 mg."""

SEED_GI_NOTE = """Subjective:
{age}-year-old {sex} presents for average-risk screening colonoscopy (last colonoscopy 10 years ago, normal) and EGD for 3 months of epigastric burning and early satiety despite omeprazole 20 mg daily. No dysphagia, melena, hematochezia, weight loss, or family history of colorectal cancer. Split-dose PEG preparation completed.

Objective:
Pre-procedure: BP 124/76, HR 68, SpO2 99% RA; ASA class II; abdomen soft with mild epigastric tenderness, no masses.

Procedure:
EGD: scope advanced to the second portion of the duodenum. Patchy erythema of the gastric antrum without ulceration; normal esophagus with Z-line at 39 cm and no Barrett's mucosa; normal duodenum. Cold forceps biopsies of the antrum and body obtained per updated Sydney protocol for H. pylori.
Colonoscopy (screening): cecum reached, confirmed by photographed appendiceal orifice and ileocecal valve; Boston Bowel Preparation Scale 8 (3-3-2); withdrawal time 11 minutes. One 8 mm sessile polyp in the sigmoid colon removed by cold snare polypectomy and retrieved. Small non-bleeding internal hemorrhoids. No other lesions.
Sedation: monitored anesthesia care by anesthesia; no complications.

Assessment/Plan:
1. Screening colonoscopy converted to therapeutic: 8 mm sigmoid polyp removed by cold snare - follow pathology; surveillance interval per USMSTF guidance based on histology.
2. Antral gastritis with dyspepsia - biopsies pending for H. pylori; increase omeprazole to 40 mg daily before breakfast; treat if H. pylori positive.
3. Internal hemorrhoids, asymptomatic - no intervention."""

SEED_UC_NOTE = """Subjective:
{age}-year-old {sex}, new patient, presents 2 hours after falling approximately 6 feet from a ladder while cleaning gutters, landing on an outstretched right arm. Reports a bleeding cut on the right forearm and right wrist pain 6/10 with weak grip. No head strike, loss of consciousness, neck pain, or anticoagulant use. Tdap 4 years ago. PMH: type 2 diabetes on metformin.

Objective:
Vitals: BP 138/84, HR 92, RR 16, Temp 98.6 F, SpO2 98% RA; fingerstick glucose 164 mg/dL.
Trauma survey: head atraumatic; cervical spine nontender with full painless range of motion (NEXUS low-risk); chest wall, pelvis, and hips nontender; shoulders and elbows with full range of motion.
Right forearm: 4.2 cm linear laceration over the dorsal mid-forearm through dermis into subcutaneous fat, contaminated with soil and leaf debris; no tendon exposure; full finger extension against resistance.
Right wrist: mild dorsal swelling and distal radius tenderness; no snuffbox tenderness. Radial pulse 2+; median, ulnar, and radial sensation intact.

Imaging:
Right wrist X-ray, 3 views, ordered and interpreted today: no fracture or dislocation; soft-tissue swelling only.

Procedure:
Laceration repair, right forearm: after local infiltration with 1% lidocaine with epinephrine, the wound was irrigated with 500 mL normal saline under pressure and debris removed; layered closure with 4-0 Vicryl deep dermal sutures and 4-0 nylon simple interrupted epidermal sutures; total repair length 4.2 cm. Tolerated well.

Assessment/Plan:
1. Contaminated 4.2 cm laceration of the right forearm in a patient with diabetes - repaired as above; start cephalexin 500 mg PO QID x 5 days for prophylaxis given soil contamination and diabetes; wound check in 48 hours, suture removal in 10-14 days.
2. Fall from 6-foot ladder with right wrist sprain - trauma survey negative and NEXUS low-risk, so cervical imaging not indicated; X-ray negative for fracture; velcro wrist splint, ice, ibuprofen 600 mg PO q6h PRN with food x 5 days; repeat X-ray in 10-14 days if radial tenderness persists.
3. Type 2 diabetes - glucose 164 mg/dL; follow up with PCP for routine diabetes care."""

SEED_BH_NOTE = """Subjective:
{age}-year-old {sex}, established patient, follow-up for major depressive disorder, recurrent, and generalized anxiety disorder. Started sertraline 50 mg 6 weeks ago; reports partial improvement in mood (5/10 from 3/10) and sleep, persistent daytime worry and rumination about work performance, and mild GI upset that resolved after week 2. PHQ-9 today 14 (prior 19); GAD-7 13 (prior 16). Denies suicidal ideation, intent, or plan; denies homicidal ideation. No alcohol or substance use.

Objective:
Mental status exam: well-groomed, cooperative, good eye contact; speech normal rate and volume; mood "better but still stressed"; affect mildly constricted and reactive; thought process linear and goal-directed; no SI/HI; no psychotic features; insight and judgment good.
Columbia Suicide Severity Rating Scale screen: negative.

Assessment/Plan:
Psychotherapy: 22 minutes of face-to-face cognitive behavioral therapy, separate from medication management, focused on identifying catastrophic thinking about work evaluations, cognitive restructuring with a thought record, and scheduling two pleasant activities; patient practiced diaphragmatic breathing in session.
1. Major depressive disorder, recurrent, moderate, partially responding - increase sertraline to 100 mg PO daily; reviewed activation and GI side effects.
2. Generalized anxiety disorder - continue CBT homework with daily thought record; hydroxyzine 25 mg PO q8h PRN anxiety, maximum 3 doses per day.
3. Safety: low acute risk; 988 crisis line reviewed. Return in 4 weeks."""

SEEDS: dict[str, dict] = {
    "SEED-PC": {
        "specialty": "Primary Care", "vendor": "ECW", "note": SEED_PC_NOTE,
        "params": {"a1c": "8.9", "prior_a1c": "7.6", "dm_plan": PC_DM_PLANS["jardiance"]},
        "icd10_codes": ["E11.65", "I10", "E78.5", "Z79.84"],
        "cpt_codes": [cpt("99214")],
    },
    "SEED-ORTHO": {
        "specialty": "Orthopedics", "vendor": "EPIC", "note": SEED_ORTHO_NOTE,
        "icd10_codes": ["M17.12"],
        "cpt_codes": [cpt("99213", ["25"]), cpt("73562", ["LT"]), cpt("20610", ["LT"]), cpt("J3301", [], 4)],
    },
    "SEED-DERM": {
        "specialty": "Dermatology", "vendor": "MODMED", "note": SEED_DERM_NOTE,
        "icd10_codes": ["L71.9", "L72.0", "L57.0"],
        "cpt_codes": [cpt("99213", ["25"]), cpt("11402"), cpt("12031"), cpt("17000")],
    },
    "SEED-CARDIO": {
        "specialty": "Cardiology", "vendor": "CERNER", "note": SEED_CARDIO_NOTE,
        "icd10_codes": ["I35.0", "I10", "E78.5"],
        "cpt_codes": [cpt("99214"), cpt("93000"), cpt("93306")],
    },
    "SEED-GI": {
        "specialty": "Gastroenterology", "vendor": "PROVATION", "note": SEED_GI_NOTE,
        "icd10_codes": ["Z12.11", "K63.5", "K29.70", "R10.13", "K64.8"],
        "cpt_codes": [cpt("43239"), cpt("45385", ["PT"])],
    },
    "SEED-UC": {
        "specialty": "Urgent Care", "vendor": "EXPERITY", "note": SEED_UC_NOTE,
        "icd10_codes": ["S51.811A", "S63.501A", "W11.XXXA", "E11.9"],
        "cpt_codes": [cpt("99204", ["25"]), cpt("12032"), cpt("73110", ["RT"])],
    },
    "SEED-BH": {
        "specialty": "Behavioral Health", "vendor": "ATHENA", "note": SEED_BH_NOTE,
        "icd10_codes": ["F33.1", "F41.1"],
        "cpt_codes": [cpt("99214"), cpt("90833")],
    },
}

ORTHO_FRAGMENTS = {
    "WRIST": {"note": ORTHO_WRIST_NOTE, "icd10_codes": ["S52.502A", "W00.0XXA"],
              "cpt_codes": [cpt("25600", ["LT"]), cpt("73110", ["LT"])]},
    "LUMBAR": {"note": ORTHO_LUMBAR_NOTE, "icd10_codes": ["M54.50"],
               "cpt_codes": [cpt("99213"), cpt("72148")]},
}


def render(template: str, patient: dict, params: dict | None = None) -> str:
    out = template.replace("{age}", str(patient["age"])).replace("{sex}", "female" if patient["sex"] == "F" else "male")
    for k, v in (params or {}).items():
        out = out.replace("{" + k + "}", v)
    assert "{" not in out, f"unfilled placeholder in note: {re.findall(r'{[a-z_]+}', out)}"
    return out


def clone_seed(seed_id: str, patient: dict, dos: str, params: dict | None = None) -> dict:
    s = SEEDS[seed_id]
    return {
        "_seed_id": seed_id,
        "_vendor": s["vendor"],
        "specialty": s["specialty"],
        "date_of_service": dos,
        "patient_meta": dict(patient),
        "soap_note": render(s["note"], patient, {**s.get("params", {}), **(params or {})}),
        "icd10_codes": list(s["icd10_codes"]),
        "cpt_codes": copy.deepcopy(s["cpt_codes"]),
        "_mutations": [],
        "_anchors": [],
    }


# ===========================================================================
# 2. MUTATION FUNCTIONS  (each returns the encounter; records a description + anchor text)
# ===========================================================================
def _replace_once(enc: dict, old: str, new: str) -> None:
    n = enc["soap_note"].count(old)
    assert n == 1, f"mutation anchor must occur exactly once (found {n}): {old[:60]!r}"
    enc["soap_note"] = enc["soap_note"].replace(old, new)


def _record(enc: dict, desc: str, anchors: list[str] = ()) -> dict:
    enc["_mutations"].append(desc)
    enc["_anchors"].extend(a for a in anchors if a)
    return enc


def _line(enc: dict, code: str) -> dict:
    return next(l for l in enc["cpt_codes"] if l["code"] == code)


def downcode_em(enc: dict, billed: str, supported: str) -> dict:
    """E/M undercoding: replace the documented-and-supported E/M level with a lower one."""
    line = _line(enc, supported)
    mods = line["modifiers"]
    line.clear()
    line.update(cpt(billed, mods))
    return _record(enc, f"Downcoded E/M {supported} -> {billed} while the note still supports {supported}")


def drop_modifier(enc: dict, code: str, modifier: str) -> dict:
    """Strip a required modifier from a claim line (e.g. 25 on the E/M, PT on 45385)."""
    line = _line(enc, code)
    assert modifier in line["modifiers"]
    line["modifiers"] = [m for m in line["modifiers"] if m != modifier]
    return _record(enc, f"Removed modifier {modifier} from {code}")


def add_bundled_line(enc: dict, column1: str, column2: str, modifiers: list[str] | None = None) -> dict:
    """NCCI unbundling: also bill the column-2 code that is a component of an already-billed column-1 code."""
    assert any(l["code"] == column1 for l in enc["cpt_codes"])
    idx = next(i for i, l in enumerate(enc["cpt_codes"]) if l["code"] == column1)
    enc["cpt_codes"].insert(idx + 1, cpt(column2, modifiers))
    return _record(enc, f"Added column-2 code {column2} alongside column-1 {column1} for the same site/session")


def swap_icd(enc: dict, old: str, new: str, position: int | None = None) -> dict:
    """Replace a diagnosis code (used for laterality flips)."""
    i = enc["icd10_codes"].index(old)
    enc["icd10_codes"][i] = new
    return _record(enc, f"ICD-10 {old} replaced with {new}")


def add_preventive_component(enc: dict) -> dict:
    """Preventive + problem visit: add an annual preventive exam (99396) to the problem-oriented visit."""
    _replace_once(enc, "presents for 3-month follow-up of type 2 diabetes mellitus and essential hypertension.",
                  "presents for an annual preventive exam and also requests evaluation of type 2 diabetes mellitus and essential hypertension, which are worse since the last visit.")
    _replace_once(enc, "Extremities: no edema;",
                  "Preventive exam: HEENT, neck, breast, abdominal, and skin exams normal; PHQ-2 negative; AUDIT-C 1.\nExtremities: no edema;")
    _replace_once(enc, "Diabetic retinal exam overdue;",
                  "4. Preventive: FIT kit given for colorectal cancer screening; screening mammogram ordered; Tdap and recombinant zoster vaccines up to date; counseled on diet and 150 minutes per week of activity.\nDiabetic retinal exam overdue;")
    enc["cpt_codes"].insert(0, cpt("99396"))
    enc["icd10_codes"].insert(0, "Z00.01")
    return _record(enc, "Added annual preventive exam (99396, Z00.01) to the same-day problem-oriented E/M")


def transplant_scenario(enc: dict, fragment: str) -> dict:
    """Swap the knee scenario for another golden orthopedic scenario fragment (wrist fracture / lumbar MRI)."""
    frag = ORTHO_FRAGMENTS[fragment]
    enc["soap_note"] = render(frag["note"], enc["patient_meta"])
    enc["icd10_codes"] = list(frag["icd10_codes"])
    enc["cpt_codes"] = copy.deepcopy(frag["cpt_codes"])
    return _record(enc, f"Scenario transplant: golden ortho fragment '{fragment}'")


def strip_conservative_therapy(enc: dict) -> dict:
    """LCD gap: remove the documented 6-week failed conservative therapy that justifies lumbar MRI 72148."""
    gap = "Has not started physical therapy; took ibuprofen intermittently for 3 days. Requests an MRI to see what is going on."
    _replace_once(enc, "for 9 weeks after lifting boxes", "for 10 days after lifting boxes")
    _replace_once(enc, "Completed 6 weeks of supervised physical therapy and scheduled naproxen 500 mg BID for 6 weeks without meaningful improvement.", gap)
    _replace_once(enc, "1. Persistent mechanical low back pain without radiculopathy, failed 6 weeks of PT and NSAIDs - MRI reviewed with patient; continue home exercise program; refer to physiatry for consideration of medial branch blocks.",
                  "1. Acute mechanical low back pain without radiculopathy or red-flag features - MRI reviewed with patient; start physical therapy 2x/week for 6 weeks and naproxen 500 mg PO BID with food for 10 days; activity as tolerated.")
    return _record(enc, "Removed documented failure of 6 weeks of PT + NSAIDs (pain now 10 days, no red flags) while 72148 stays billed", [gap])


def set_ak_count(enc: dict, n: int) -> dict:
    """Golden variant: n actinic keratoses destroyed (17000 + 17003 x (n-1))."""
    _replace_once(enc, "Scalp, vertex: one 6 mm erythematous, gritty, adherent scaly papule consistent with actinic keratosis.",
                  f"Scalp and forehead: {n} erythematous, gritty, adherent scaly papules 4-7 mm consistent with actinic keratoses.")
    _replace_once(enc, "to 1 actinic keratosis of the scalp vertex.", f"to {n} actinic keratoses of the scalp and forehead.")
    _replace_once(enc, "3. Actinic keratosis, scalp - treated", f"3. Actinic keratoses x{n}, scalp and forehead - treated")
    idx = next(i for i, l in enumerate(enc["cpt_codes"]) if l["code"] == "17000")
    enc["cpt_codes"].insert(idx + 1, cpt("17003", [], n - 1))
    return _record(enc, f"Golden variant: {n} actinic keratoses destroyed (17000 + 17003 x{n - 1})")


def inject_negated_history_dx(enc: dict) -> dict:
    """Negation/history trap: add a denied-symptom + historical rule-out to the note and code it as active angina."""
    trap = "Denies acute chest pain; prior rule-out MI in 2022 (serial troponins negative, discharged from the ED)."
    _replace_once(enc, "Denies chest pain, orthopnea, PND, or palpitations.", trap + " Denies orthopnea, PND, or palpitations.")
    enc["icd10_codes"].insert(0, "I20.9")
    return _record(enc, "Inserted denied chest pain + 2022 rule-out MI history and coded it as active angina I20.9", [trap])


def strip_echo_indication(enc: dict) -> dict:
    """LCD gap: rewrite the visit as asymptomatic surveillance so TTE 93306 has no qualifying indication."""
    indication = "Requests a routine echocardiogram for screening because a coworker was recently diagnosed with heart failure."
    _replace_once(enc, "presents with 6 weeks of progressive exertional dyspnea, now after one flight of stairs, and one episode of near-syncope while carrying groceries 2 weeks ago. Denies chest pain, orthopnea, PND, or palpitations. No prior echocardiogram.",
                  "presents for annual follow-up and feels well; walks 2 miles daily without limitation. Denies chest pain, dyspnea, orthopnea, PND, palpitations, presyncope, or syncope. " + indication)
    _replace_once(enc, "Vitals: BP 142/78,", "Vitals: BP 128/76,")
    _replace_once(enc, "CV: harsh grade 3/6 crescendo-decrescendo systolic murmur at the upper sternal border radiating to both carotids; soft single S2; no S3. Carotid upstrokes delayed.",
                  "CV: regular rate and rhythm, normal S1 and S2, no murmurs, rubs, or gallops. Carotid upstrokes normal.")
    _replace_once(enc, "left ventricular hypertrophy by voltage criteria with secondary repolarization changes; no acute ST changes.",
                  "normal axis and intervals; no ST-T abnormalities; unchanged from 2025.")
    _replace_once(enc, "calcified trileaflet aortic valve, peak velocity 4.2 m/s, mean gradient 44 mmHg, aortic valve area 0.8 cm2 (severe aortic stenosis); LVEF 60%; concentric LVH; normal RV function.",
                  "normal LV size and wall thickness, LVEF 60%; trileaflet aortic valve without stenosis; trace mitral regurgitation; normal RV function.")
    _replace_once(enc, "1. Severe symptomatic aortic stenosis (exertional dyspnea, near-syncope), new diagnosis - referred to the structural heart team for TAVR versus SAVR evaluation; coronary CTA ordered for procedural planning. Avoid strenuous exertion; reviewed warning symptoms that warrant calling 911.\n2. Essential hypertension - continue amlodipine 10 mg; avoid aggressive afterload reduction pending valve intervention.",
                  "1. Essential hypertension, controlled - continue amlodipine 10 mg.\n2. Screening echocardiogram at patient request - structurally normal heart; no further imaging indicated.")
    _replace_once(enc, "3. Hyperlipidemia - continue rosuvastatin 20 mg.", "3. Hyperlipidemia - continue rosuvastatin 20 mg. Return in 12 months.")
    enc["icd10_codes"] = ["I10", "E78.5", "Z13.6"]
    line = _line(enc, "99214")
    line.clear()
    line.update(cpt("99213"))
    return _record(enc, "Removed every qualifying TTE indication (symptoms, murmur, abnormal ECG/echo); visit is asymptomatic screening (Z13.6) with 93306 still billed", [indication])


def strip_psychotherapy_minutes(enc: dict) -> dict:
    """Psychotherapy time gate: delete the documented psychotherapy minutes but keep the add-on code."""
    m = re.search(r"Psychotherapy: (\d+) minutes of face-to-face ", enc["soap_note"])
    assert m, "psychotherapy time sentence not found"
    _replace_once(enc, m.group(0), "Psychotherapy: face-to-face ")
    _replace_once(enc, ", separate from medication management,", " in addition to medication management,")
    gap = audit_core.first_line_matching(enc["soap_note"], r"psychotherap")
    return _record(enc, f"Deleted the documented psychotherapy duration ({m.group(1)} min); add-on code unchanged", [gap])


def extend_psychotherapy_90836(enc: dict) -> dict:
    """Golden variant: 40-minute exposure-based CBT session billed with 90836 instead of 90833."""
    _replace_once(enc, "Psychotherapy: 22 minutes of face-to-face cognitive behavioral therapy, separate from medication management, focused on identifying catastrophic thinking about work evaluations, cognitive restructuring with a thought record, and scheduling two pleasant activities; patient practiced diaphragmatic breathing in session.",
                  "Psychotherapy: 40 minutes of face-to-face cognitive behavioral therapy, separate from medication management, focused on building an exposure hierarchy for avoided work meetings, completing the first in-session imaginal exposure with SUDS ratings, and cognitive restructuring of predicted negative evaluation.")
    line = _line(enc, "90833")
    line.clear()
    line.update(cpt("90836"))
    return _record(enc, "Golden variant: 40-minute psychotherapy session billed as 90836")


# ===========================================================================
# 3. CASE TABLE (order = encounter id order; clean controls first)
# ===========================================================================
P = lambda age, sex, payer: {"age": age, "sex": sex, "payer": payer}  # noqa: E731

CASES: list[dict] = [
    # ---- 7 clean controls --------------------------------------------------
    dict(suffix="CLEAN", seed="SEED-PC", patient=P(62, "F", "Medicare Part B (Noridian)"), dos="2026-10-06"),
    dict(suffix="CLEAN", seed="SEED-PC", patient=P(58, "M", "Aetna Choice POS II"), dos="2026-10-08",
         params={"a1c": "9.2", "prior_a1c": "7.9", "dm_plan": PC_DM_PLANS["semaglutide"]},
         mutate=[lambda e: _record(e, "Clean variant: different patient, A1c values, and GLP-1 RA instead of SGLT2i")]),
    dict(suffix="CLEAN", seed="SEED-ORTHO", patient=P(64, "M", "Medicare Part B (Novitas)"), dos="2026-10-07"),
    dict(suffix="CLEAN", seed="SEED-DERM", patient=P(58, "F", "BCBS PPO"), dos="2026-10-09"),
    dict(suffix="CLEAN", seed="SEED-CARDIO", patient=P(78, "M", "Medicare Part B (NGS)"), dos="2026-10-13"),
    dict(suffix="CLEAN", seed="SEED-GI", patient=P(66, "F", "Medicare Part B (Palmetto GBA)"), dos="2026-10-14"),
    dict(suffix="CLEAN", seed="SEED-UC", patient=P(46, "M", "UnitedHealthcare Choice Plus"), dos="2026-10-11"),
    # ---- Primary Care errors ----------------------------------------------
    dict(suffix="EM_UNDER", seed="SEED-PC", patient=P(62, "F", "Medicare Part B (Noridian)"), dos="2026-10-15",
         category="EM_UNDERCODING", fix="Upgrade 99213 -> 99214",
         mutate=[lambda e: downcode_em(e, "99213", "99214")]),
    dict(suffix="EM_UNDER", seed="SEED-PC", patient=P(71, "M", "Medicare Advantage (Humana Gold Plus)"), dos="2026-10-16",
         params={"a1c": "8.4", "prior_a1c": "7.1"}, category="EM_UNDERCODING", fix="Upgrade 99213 -> 99214",
         mutate=[lambda e: downcode_em(e, "99213", "99214")]),
    dict(suffix="EM_UNDER", seed="SEED-PC", patient=P(55, "F", "BCBS PPO"), dos="2026-10-20",
         params={"a1c": "9.6", "prior_a1c": "8.1", "dm_plan": PC_DM_PLANS["semaglutide"]},
         category="EM_UNDERCODING", fix="Upgrade 99213 -> 99214",
         mutate=[lambda e: downcode_em(e, "99213", "99214")]),
    dict(suffix="MOD_25", seed="SEED-PC", patient=P(52, "F", "Aetna Choice POS II"), dos="2026-10-21",
         category="MODIFIER_25_MISSING", fix="Append modifier 25 to 99214",
         mutate=[add_preventive_component]),
    # ---- Orthopedics errors -----------------------------------------------
    dict(suffix="LATERAL", seed="SEED-ORTHO", patient=P(69, "F", "Medicare Part B (Novitas)"), dos="2026-10-22",
         category="LATERALITY_MISMATCH", fix="Correct ICD-10 M17.11 -> M17.12 (left knee)",
         mutate=[lambda e: swap_icd(e, "M17.12", "M17.11")]),
    dict(suffix="LATERAL", seed="SEED-ORTHO", patient=P(67, "F", "Medicare Part B (Novitas)"), dos="2026-10-23",
         category="LATERALITY_MISMATCH", fix="Correct ICD-10 S52.501A -> S52.502A (left distal radius)",
         mutate=[lambda e: transplant_scenario(e, "WRIST"), lambda e: swap_icd(e, "S52.502A", "S52.501A")]),
    dict(suffix="MOD_25", seed="SEED-ORTHO", patient=P(59, "M", "Cigna Open Access Plus"), dos="2026-10-26",
         category="MODIFIER_25_MISSING", fix="Append modifier 25 to 99213",
         mutate=[lambda e: drop_modifier(e, "99213", "25")]),
    dict(suffix="LCD", seed="SEED-ORTHO", patient=P(44, "M", "UnitedHealthcare Choice Plus"), dos="2026-10-27",
         category="LCD_MEDICAL_NECESSITY", fix="Hold 72148: document >= 6 weeks failed conservative therapy or red flags",
         mutate=[lambda e: transplant_scenario(e, "LUMBAR"), strip_conservative_therapy]),
    # ---- Dermatology errors -----------------------------------------------
    dict(suffix="MOD_25", seed="SEED-DERM", patient=P(63, "M", "Medicare Part B (Noridian)"), dos="2026-10-28",
         category="MODIFIER_25_MISSING", fix="Append modifier 25 to 99213",
         mutate=[lambda e: drop_modifier(e, "99213", "25")]),
    dict(suffix="MOD_25", seed="SEED-DERM", patient=P(71, "F", "Medicare Part B (Noridian)"), dos="2026-10-29",
         category="MODIFIER_25_MISSING", fix="Append modifier 25 to 99213",
         mutate=[lambda e: set_ak_count(e, 5), lambda e: drop_modifier(e, "99213", "25")]),
    dict(suffix="NCCI", seed="SEED-DERM", patient=P(49, "F", "BCBS PPO"), dos="2026-10-30",
         category="NCCI_UNBUNDLING", fix="Remove 12001 (bundled into 12031, same wound)",
         mutate=[lambda e: add_bundled_line(e, "12031", "12001")]),
    # ---- Cardiology errors ------------------------------------------------
    dict(suffix="NEGATION", seed="SEED-CARDIO", patient=P(74, "F", "Medicare Part B (NGS)"), dos="2026-11-02",
         category="NEGATION_TRAP", fix="Remove I20.9 (chest pain denied; 2022 MI ruled out)",
         mutate=[inject_negated_history_dx]),
    dict(suffix="LCD", seed="SEED-CARDIO", patient=P(61, "M", "Medicare Part B (NGS)"), dos="2026-11-03",
         category="LCD_MEDICAL_NECESSITY", fix="Hold 93306: no qualifying indication documented (ABN required)",
         mutate=[strip_echo_indication]),
    # ---- Gastroenterology errors ------------------------------------------
    dict(suffix="MOD_PT", seed="SEED-GI", patient=P(68, "M", "Medicare Part B (Palmetto GBA)"), dos="2026-11-04",
         category="MODIFIER_PT_MISSING", fix="Append modifier PT to 45385",
         mutate=[lambda e: drop_modifier(e, "45385", "PT")]),
    dict(suffix="NCCI", seed="SEED-GI", patient=P(70, "F", "Medicare Part B (Palmetto GBA)"), dos="2026-11-05",
         category="NCCI_UNBUNDLING", fix="Remove 43235 (bundled into 43239)",
         mutate=[lambda e: add_bundled_line(e, "43239", "43235")]),
    # ---- Urgent Care error ------------------------------------------------
    dict(suffix="NCCI_EM", seed="SEED-UC", patient=P(51, "M", "UnitedHealthcare Choice Plus"), dos="2026-11-06",
         category="NCCI_UNBUNDLING", secondary=["EM_UNDERCODING"], fix="Remove 12002 (bundled into 12032); upgrade 99202 -> 99204",
         mutate=[lambda e: add_bundled_line(e, "12032", "12002"), lambda e: downcode_em(e, "99202", "99204")]),
    # ---- Behavioral Health errors -----------------------------------------
    dict(suffix="PSYCH_TIME", seed="SEED-BH", patient=P(34, "F", "Cigna Open Access Plus"), dos="2026-11-09",
         category="PSYCHOTHERAPY_TIME_MISSING", fix="Remove 90833 or document psychotherapy minutes (16-37 min)",
         mutate=[strip_psychotherapy_minutes]),
    dict(suffix="PSYCH_TIME", seed="SEED-BH", patient=P(27, "M", "Aetna Choice POS II"), dos="2026-11-10",
         category="PSYCHOTHERAPY_TIME_MISSING", fix="Remove 90836 or document psychotherapy minutes (38-52 min)",
         mutate=[extend_psychotherapy_90836, strip_psychotherapy_minutes]),
]


def expected_delta(enc: dict, category: str, secondary: list[str]) -> float:
    """Ground-truth dollar delta, computed independently from the fee schedule and claim."""
    lines = {l["code"]: l for l in enc["cpt_codes"]}
    total = 0.0
    for cat in [category, *secondary]:
        if cat == "EM_UNDERCODING":
            billed = next(c for c in lines if c in audit_core.EM_CODES)
            target = {"99213": "99214", "99202": "99204"}[billed]
            total += fee(target) - fee(billed)
        elif cat == "MODIFIER_25_MISSING":
            total += next(l["billed_usd"] for c, l in lines.items() if c in audit_core.EM_CODES)
        elif cat == "LATERALITY_MISMATCH":
            total += audit_core.claim_total(enc)
        elif cat == "NCCI_UNBUNDLING":
            total += sum(lines[c2]["billed_usd"] for (c1, c2) in audit_core.NCCI_PAIRS if c1 in lines and c2 in lines)
        elif cat == "LCD_MEDICAL_NECESSITY":
            total += sum(lines[c]["billed_usd"] for c in ("72148", "93306") if c in lines)
        elif cat == "NEGATION_TRAP":
            total += next(l["billed_usd"] for c, l in lines.items() if c in audit_core.EM_CODES)
        elif cat == "MODIFIER_PT_MISSING":
            total += lines["45385"]["billed_usd"] * audit_core.SCREENING_CONVERSION_COINSURANCE_2026
        elif cat == "PSYCHOTHERAPY_TIME_MISSING":
            total += sum(l["billed_usd"] for c, l in lines.items() if c in audit_core.PSYCHOTHERAPY_ADDON_CODES)
    return round(total, 2)


# ===========================================================================
# 4. SEEDED LLM FINDINGS (offline mode): hand-authored, deliberately not a perfect oracle
# ===========================================================================
SEEDED_LLM: dict[str, list[dict]] = {
    "ENC-002": [dict(  # the one false positive: clean 99214 pushed to 99215 with a paraphrased quote
        category="EM_UNDERCODING", severity="UNDERCODED", code_affected="99214", recommended_code="99215",
        rationale="Rising A1c with new osmotic symptoms may represent a severe exacerbation of a chronic illness, supporting high-complexity MDM. Billed 99214 may undercapture the visit.",
        verbatim_quote="A1c worsened markedly with polyuria, indicating severe exacerbation of diabetes requiring escalation",
        confidence=0.62)],
    "ENC-008": [dict(
        category="EM_UNDERCODING", severity="UNDERCODED", code_affected="99213", recommended_code="99214",
        rationale="Two chronic illnesses with exacerbation (uncontrolled DM2 with A1c 8.9%, HTN above goal) plus prescription drug management (new empagliflozin, lisinopril titration) meet Moderate MDM. That supports 99214, not 99213.",
        verbatim_quote="1. Type 2 DM with hyperglycemia, uncontrolled, A1c 8.9% - add empagliflozin (Jardiance) 10 mg PO daily; continue metformin 1000 mg BID.",
        confidence=0.96)],
    "ENC-009": [dict(
        category="EM_UNDERCODING", severity="UNDERCODED", code_affected="99213", recommended_code="99214",
        rationale="Uncontrolled DM2 (A1c 8.4%) and above-goal hypertension are two chronic illnesses with progression, and the lisinopril dose increase is prescription drug management. Problems and risk are both Moderate, so 99214 is supported.",
        verbatim_quote="2. Essential hypertension, above goal on home and office readings - increase lisinopril to 20 mg PO daily.",
        confidence=0.94)],
    "ENC-010": [dict(
        category="EM_UNDERCODING", severity="UNDERCODED", code_affected="99213", recommended_code="99214",
        rationale="Two chronic illnesses with exacerbation and a new GLP-1 receptor agonist plus ACE inhibitor titration meet Moderate MDM on problems and risk. The visit supports 99214.",
        verbatim_quote="1. Type 2 DM with hyperglycemia, uncontrolled, A1c 9.6% - add semaglutide 0.25 mg SC weekly x 4 weeks, then 0.5 mg weekly; continue metformin 1000 mg BID.",
        confidence=0.93)],
    "ENC-015": [dict(
        category="LCD_MEDICAL_NECESSITY", severity="DENIAL_RISK", code_affected="72148", recommended_code="",
        rationale="Lumbar MRI for 10 days of mechanical low back pain without red flags fails LCD criteria, which require 6 weeks of failed conservative therapy. Physical therapy has not been started.",
        verbatim_quote="Has not started physical therapy; took ibuprofen intermittently for 3 days.",
        confidence=0.92)],
    "ENC-019": [dict(
        category="NEGATION_TRAP", severity="COMPLIANCE_RISK", code_affected="I20.9", recommended_code="",
        rationale="The note explicitly denies chest pain and describes a 2022 MI rule-out with negative troponins, so active angina I20.9 is unsupported. The documented diagnoses are aortic stenosis, hypertension, and hyperlipidemia.",
        verbatim_quote="Denies acute chest pain; prior rule-out MI in 2022 (serial troponins negative, discharged from the ED).",
        confidence=0.95)],
    "ENC-020": [dict(
        category="LCD_MEDICAL_NECESSITY", severity="DENIAL_RISK", code_affected="93306", recommended_code="",
        rationale="The patient is asymptomatic with a normal exam and ECG, and the echo was ordered for screening at patient request. Medicare does not cover TTE for screening without a qualifying indication, so the claim needs an ABN or should be held.",
        verbatim_quote="Requests a routine echocardiogram for screening because a coworker was recently diagnosed with heart failure.",
        confidence=0.91)],
    "ENC-021": [dict(
        category="MODIFIER_PT_MISSING", severity="COMPLIANCE_RISK", code_affected="45385", recommended_code="",
        rationale="The colonoscopy began as an average-risk Medicare screening and became therapeutic with snare polypectomy, which requires modifier PT. Without it the beneficiary is wrongly charged deductible and coinsurance.",
        verbatim_quote="1. Screening colonoscopy converted to therapeutic: 8 mm sigmoid polyp removed by cold snare - follow pathology; surveillance interval per USMSTF guidance based on histology.",
        confidence=0.84)],
    "ENC-023": [dict(
        category="EM_UNDERCODING", severity="UNDERCODED", code_affected="99202", recommended_code="99204",
        rationale="A fall from 6 feet with a trauma survey and fracture workup is an acute complicated injury, and starting cephalexin and prescription-strength ibuprofen is prescription drug management. Separately from the repair, MDM is Moderate, which supports 99204.",
        verbatim_quote="2. Fall from 6-foot ladder with right wrist sprain - trauma survey negative and NEXUS low-risk, so cervical imaging not indicated; X-ray negative for fracture; velcro wrist splint, ice, ibuprofen 600 mg PO q6h PRN with food x 5 days; repeat X-ray in 10-14 days if radial tenderness persists.",
        confidence=0.91)],
}


def seeded_llm_findings(enc: dict) -> list[dict]:
    short = enc["encounter_id"][:7]
    out = []
    for i, f in enumerate(SEEDED_LLM.get(short, [])):
        aff, rec = f["code_affected"], f["recommended_code"]
        lines = {l["code"]: l for l in enc["cpt_codes"]}
        if f["severity"] == "UNDERCODED":
            dollars = fee(rec) - fee(aff)
            action = f"Upgrade CPT {aff} to {rec} (+{audit_core.money(dollars)})"
        elif f["category"] == "MODIFIER_PT_MISSING":
            dollars = lines[aff]["billed_usd"] * audit_core.SCREENING_CONVERSION_COINSURANCE_2026
            action = f"Append modifier PT to {aff}; waives beneficiary cost-sharing ({audit_core.money(dollars)} coinsurance misbilling prevented)"
        elif f["category"] == "NEGATION_TRAP":
            dollars = next(l["billed_usd"] for c, l in lines.items() if c in audit_core.EM_CODES)
            action = f"Remove ICD-10 {aff}; code only documented active conditions ({audit_core.money(dollars)} recoupment exposure)"
        else:
            dollars = lines[aff]["billed_usd"]
            action = f"Hold CPT {aff} pending documented medical necessity or a signed ABN ({audit_core.money(dollars)} denial prevented)"
        out.append({
            "finding_id": f"LLM-{short}-{i}",
            "engine": "LLM_SEMANTIC",
            "rule_id": None,
            "category": f["category"],
            "severity": f["severity"],
            "code_affected": aff,
            "recommended_action": action,
            "rationale": f["rationale"],
            "verbatim_quote": f["verbatim_quote"],
            "quote_verified": False,  # decided by the real Stage 3 verifier
            "dollar_impact": round(dollars, 2),
            "confidence": f["confidence"],
        })
    return out


# ===========================================================================
# 5. RAW LEGACY EHR DUMP (rendered from the final note, so it always matches)
# ===========================================================================
ABBREV = [
    (r"\byear-old\b", "Y/O"), (r"\bfemale\b", "F"), (r"\bmale\b", "M"), (r"\bpatient\b", "PT"),
    (r"\bestablished\b", "EST"), (r"\bhistory\b", "HX"), (r"\bwithout\b", "W/O"), (r"\bwith\b", "W/"),
    (r"\bfollow-up\b", "F/U"), (r"\bfollow up\b", "F/U"), (r"\bleft\b", "LT"), (r"\bright\b", "RT"),
    (r"\btype 2 diabetes mellitus\b", "DM2"), (r"\btype 2 diabetes\b", "DM2"), (r"\bhypertension\b", "HTN"),
    (r"\bhyperlipidemia\b", "HLD"), (r"\bapproximately\b", "APPROX"), (r"\bminutes\b", "MIN"),
    (r"\bweeks\b", "WKS"), (r"\bmonths\b", "MOS"), (r"\bdegrees\b", "DEG"), (r"\bX-rays?\b", "XR"),
    (r"\bdenies\b", "DENIES"), (r"\bno\b", "NEG"), (r"\breviewed\b", "REV'D"), (r"\bprescription\b", "RX"),
    (r"\btreatment\b", "TX"), (r"\bdiagnosis\b", "DX"), (r"\bsymptoms\b", "SX"), (r"\bfracture\b", "FX"),
    (r"\bbilateral(ly)?\b", "BIL"), (r"\bphysical therapy\b", "PT/THER"), (r"\band\b", "+"),
    (r"\bevery\b", "Q"), (r"\bmedications\b", "MEDS"), (r"\bassessment\b", "ASSMT"),
]
SECTION_CODES = {
    "Subjective": ("SUBJ", "HPI^SUBJECTIVE"), "Objective": ("OBJ", "PE^OBJECTIVE"),
    "Imaging": ("IMG", "RAD^IMAGING RESULT"), "Procedure": ("PROC", "OP^PROCEDURE NOTE"),
    "Assessment/Plan": ("A/P", "AP^ASSESSMENT AND PLAN"),
}
DEPT = {"Primary Care": "FM", "Orthopedics": "ORTHO", "Dermatology": "DERM", "Cardiology": "CARD",
        "Gastroenterology": "GI_ENDO", "Urgent Care": "UC", "Behavioral Health": "PSYCH"}
VENDOR_HDR = {
    "ECW": "ECW_EXPORT_V9", "EPIC": "EPIC_CLARITY_EXTRACT_2026", "MODMED": "EMA_DERM_CSV2HL7",
    "CERNER": "MILLENNIUM_POWERCHART_ORU", "PROVATION": "PROVATION_MD_GI_V7",
    "EXPERITY": "EXPERITY_UC_EXPORT", "ATHENA": "ATHENAONE_CCDA_FLAT",
}


def _abbreviate(text: str) -> str:
    for rx, rep in ABBREV:
        text = re.sub(rx, rep, text, flags=re.IGNORECASE)
    text = text.upper()
    return text.replace("|", "\\F\\").replace("^", "\\S\\").replace("~", "\\R\\")


def _sections(note: str) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for raw in note.splitlines():
        line = raw.strip()
        m = re.match(r"^(Subjective|Objective|Assessment/Plan|Procedure|Imaging):\s*(.*)$", line)
        if m:
            out.append((m.group(1), [m.group(2)] if m.group(2) else []))
        elif line and out:
            out[-1][1].append(line)
    return out


def render_raw_dump(enc: dict, idx: int) -> str:
    vendor = enc["_vendor"]
    pm = enc["patient_meta"]
    dos = enc["date_of_service"].replace("-", "")
    born = date.fromisoformat(enc["date_of_service"]).year - pm["age"]
    rnd = random.Random(1000 + idx)
    ts = f"{dos}{rnd.randint(7, 17):02d}{rnd.randint(0, 59):02d}{rnd.randint(0, 59):02d}"
    enc_no = f"ENC{idx:03d}"
    seg = [
        f"HDR|{VENDOR_HDR[vendor]}|{enc_no}||{ts}|BATCH{rnd.randint(1000, 9999)}",
        f"MSH|^~\\&|{vendor}|SYNTH_{enc['specialty'].upper().replace(' ', '_')}|PREBILL|AUDIT|{ts}||ORU^R01|{enc_no}|P|2.5.1",
        f"PID|1||SYN{rnd.randint(100000, 999999)}^^^{vendor}^MR||SYNTHETIC^PATIENT^{idx:03d}||{born}0101|{pm['sex']}|||***REDACTED***|||||||",
        f"IN1|1|{_abbreviate(pm['payer'])}|||||||||||||||||||||||||||||||||||||||||||",
        f"PV1|1|O|{DEPT[enc['specialty']]}^RM{rnd.randint(1, 12)}||||{rnd.randint(1000000000, 1999999999)}^PROVIDER^SYNTH|||||||||||{enc_no}||||||||||||||||||||||||||{dos}",
    ]
    obx = 0
    for header, lines in _sections(enc["soap_note"]):
        short, loinc = SECTION_CODES[header]
        body = _abbreviate(" ".join(lines))
        chunks = textwrap.wrap(body, width=rnd.choice((68, 72, 76)), break_long_words=False) or [""]
        for j, chunk in enumerate(chunks):
            obx += 1
            cont = "" if j == 0 else "(CONT) "
            seg.append(f"OBX|{obx}|TX|{loinc}||{short}: {cont}{chunk}" if j == 0 else f"OBX|{obx}|TX|{loinc}||{cont}{chunk}\\.br\\")
    for i, code in enumerate(enc["icd10_codes"], 1):
        seg.append(f"DG1|{i}||{code.replace('.', '')}^^I10C||{ts[:8]}|F")
    for i, line in enumerate(enc["cpt_codes"], 1):
        mods = "^".join(line["modifiers"]) or ""
        seg.append(f"FT1|{i}||{enc_no}|{ts[:8]}||CG|{line['code']}^{_abbreviate(line['description'])[:40]}^CPT|||{line.get('units', 1)}||{line['billed_usd']:.2f}|||||||||{mods}")
    seg.append(f"TRL|{len(seg) + 1}|EOF")
    return "\n".join(seg)


# ===========================================================================
# 6. LIVE MODE HELPERS (Sonnet rewrite + real Haiku pipeline)
# ===========================================================================
def _anchor_lines(enc: dict) -> list[str]:
    note = enc["soap_note"]
    anchors = list(enc["_anchors"])
    for header in ("Assessment/Plan", "Procedure", "Imaging"):
        anchors.extend(audit_core.section_lines(note, header))
    anchors.extend(l.strip() for l in note.splitlines() if re.search(r"\b(left|right)\b", l, re.I))
    anchors.extend(f["verbatim_quote"] for f in seeded_llm_findings(enc) if audit_core.quote_in_note(f["verbatim_quote"], note))
    seen, out = set(), []
    for a in anchors:
        if a and a not in seen:
            seen.add(a)
            out.append(a)
    return out


def rewrite_note_live(client, enc: dict) -> tuple[str, bool]:
    """Ask Sonnet to vary wording of non-anchor text; fall back to seed text if any invariant breaks."""
    anchors = _anchor_lines(enc)
    prompt = (
        "Rewrite this synthetic outpatient SOAP note so it reads like a different clinician wrote it: vary sentence "
        "structure and phrasing in non-protected sentences, keeping every clinical fact, value, medication, dose, "
        "negation, and laterality exactly. Keep the section headers exactly as written, each on its own line "
        "(Subjective:, Objective:, Assessment/Plan:, plus Procedure:/Imaging: if present). Do not add new findings, "
        "diagnoses, durations, or minutes. Copy each PROTECTED line below character-for-character.\n\n"
        "<protected_lines>\n" + "\n".join(anchors) + "\n</protected_lines>\n\n"
        "<soap_note>\n" + enc["soap_note"] + "\n</soap_note>"
    )
    schema = {
        "type": "object",
        "properties": {"soap_note": {"type": "string"}},
        "required": ["soap_note"],
        "additionalProperties": False,
    }
    guard = _require_guard()
    reservation = guard.reserve(spend_guard.estimate_usd(GENERATOR_MODEL, len(prompt), 16000))
    if reservation is None:
        raise BudgetExhausted(f"rewrite of {enc['encounter_id']} would exceed the ${guard.cap / spend_guard.MICRO:.2f} budget")
    actual = None
    try:
        resp = client.beta.messages.create(
            model=GENERATOR_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
        )
        # A server-side fallback may serve another model; price whatever actually answered.
        actual = spend_guard.cost_usd(getattr(resp, "model", None) or GENERATOR_MODEL, resp.usage)
        if resp.stop_reason in ("refusal", "max_tokens"):
            return enc["soap_note"], False
        text = next(b.text for b in resp.content if b.type == "text")
        new_note = json.loads(text)["soap_note"].strip()
    except Exception as exc:  # network/API issues -> keep the seed text
        print(f"  rewrite failed ({type(exc).__name__}); keeping seed text", file=sys.stderr)
        return enc["soap_note"], False
    finally:
        guard.settle(reservation, actual)

    ok = all(h in new_note for h in ("Subjective:", "Objective:", "Assessment/Plan:"))
    ok = ok and all(a in new_note for a in anchors)
    before = [(f["rule_id"], f["code_affected"]) for f in audit_core.run_rule_engine(enc)]
    after = [(f["rule_id"], f["code_affected"]) for f in audit_core.run_rule_engine({**enc, "soap_note": new_note})]
    ok = ok and before == after
    return (new_note, True) if ok else (enc["soap_note"], False)


# ===========================================================================
# 7. BUILD
# ===========================================================================
PUBLIC_KEYS = ("encounter_id", "specialty", "date_of_service", "patient_meta", "raw_legacy_ehr_dump",
               "soap_note", "icd10_codes", "cpt_codes", "ground_truth", "baseline_audit")


def build_encounters() -> list[dict]:
    encounters = []
    for i, case in enumerate(CASES, 1):
        enc = clone_seed(case["seed"], case["patient"], case["dos"], case.get("params"))
        for fn in case.get("mutate", []):
            enc = fn(enc)
        enc["encounter_id"] = f"ENC-{i:03d}-{case['suffix']}"
        category = case.get("category", "CLEAN")
        secondary = case.get("secondary", [])
        is_clean = category == "CLEAN"
        enc["ground_truth"] = {
            "has_error": not is_clean,
            "category": category,
            "secondary_categories": secondary,
            "expected_code_fix": None if is_clean else case["fix"],
            "expected_delta_usd": 0 if is_clean else expected_delta(enc, category, secondary),
            "mutation": "" if is_clean else "; ".join(enc["_mutations"]),
            "seed_id": case["seed"],
        }
        if is_clean and enc["_mutations"]:
            enc["ground_truth"]["mutation"] = ""
        encounters.append(enc)
    return encounters


def finalize(enc: dict, idx: int, findings: list[dict], latency_ms: int, source: str) -> dict:
    enc["raw_legacy_ehr_dump"] = render_raw_dump(enc, idx)
    enc["baseline_audit"] = {"latency_ms": latency_ms, "source": source, "findings": findings}
    return {k: enc[k] for k in PUBLIC_KEYS}


def run_offline(encounters: list[dict]) -> list[dict]:
    out = []
    for i, enc in enumerate(encounters, 1):
        rules = audit_core.run_rule_engine(enc)
        llm = seeded_llm_findings(enc)
        findings = audit_core.verify_quotes(rules + llm, enc["soap_note"])
        latency = random.Random(i).randint(430, 780)
        out.append(finalize(enc, i, findings, latency, "seeded"))
    return out


class BudgetExhausted(RuntimeError):
    pass


def _require_guard() -> spend_guard.SpendGuard:
    import lambda_handler

    guard = lambda_handler.get_guard()
    if guard is None:
        raise BudgetExhausted("no spend ledger configured")
    return guard


def run_live(encounters: list[dict], rewrite: bool) -> list[dict]:
    import lambda_handler  # imports anthropic lazily

    client = lambda_handler.get_client()
    out = []
    for i, enc in enumerate(encounters, 1):
        if rewrite:
            new_note, ok = rewrite_note_live(client, enc)
            print(f"  {enc['encounter_id']}: rewrite {'accepted' if ok else 'rejected -> seed text'}")
            enc["soap_note"] = new_note
        public = {k: enc[k] for k in ("encounter_id", "specialty", "date_of_service", "patient_meta",
                                       "soap_note", "icd10_codes", "cpt_codes")}
        t0 = time.perf_counter()
        result = lambda_handler.audit_encounter(public, client=client)
        latency = int(round((time.perf_counter() - t0) * 1000))
        if result["llm_status"].startswith("budget_"):
            # Never write a half-live baseline that silently lacks LLM findings.
            raise BudgetExhausted(f"{enc['encounter_id']}: {result['llm_status']} ({result['llm_error']})")
        if result["llm_status"] != "ok":
            print(f"  {enc['encounter_id']}: llm_status={result['llm_status']} {result['llm_error']}", file=sys.stderr)
        out.append(finalize(enc, i, result["findings"], latency, "live"))
    return out


def validate(encounters: list[dict], strict_seeded: bool) -> None:
    assert len(encounters) == 25
    assert [e["ground_truth"]["category"] == "CLEAN" for e in encounters[:7]] == [True] * 7
    for e in encounters:
        gt = e["ground_truth"]
        fs = e["baseline_audit"]["findings"]
        for f in fs:
            if f["quote_verified"]:
                assert f["verbatim_quote"] in e["soap_note"], (e["encounter_id"], f["finding_id"])
        if not strict_seeded:
            continue
        cats = {gt["category"], *gt["secondary_categories"]}
        if gt["has_error"]:
            catching = [f for f in fs if f["category"] in cats]
            got = round(sum(f["dollar_impact"] for f in catching), 2)
            assert catching, f"{e['encounter_id']}: no finding catches {cats}"
            assert got == gt["expected_delta_usd"], f"{e['encounter_id']}: findings ${got} != expected ${gt['expected_delta_usd']}"
            assert all(f["quote_verified"] for f in fs), e["encounter_id"]
    if strict_seeded:
        unverified = [f for e in encounters for f in e["baseline_audit"]["findings"] if not f["quote_verified"]]
        assert len(unverified) == 1 and unverified[0]["confidence"] <= 0.65, "exactly one unverified (FP) finding expected"
        low = [f for e in encounters if e["ground_truth"]["has_error"] for f in e["baseline_audit"]["findings"] if f["confidence"] < 0.90]
        assert len(low) == 1, "exactly one error-case finding below 0.90 expected"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="seeded LLM findings, no API calls")
    mode.add_argument("--live", action="store_true", help="Sonnet rewrite + real Haiku audit (needs ANTHROPIC_API_KEY)")
    ap.add_argument("--skip-rewrite", action="store_true", help="live mode: keep seed note text, only run the Haiku audit")
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    args = ap.parse_args()

    spend_guard.load_dotenv()
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    live = args.live or (not args.offline and has_key)
    if live and not has_key:
        ap.error("--live requires ANTHROPIC_API_KEY")

    encounters = build_encounters()
    if live:
        print(f"LIVE mode: rewrite={'off' if args.skip_rewrite else GENERATOR_MODEL}, audit={AUDIT_MODEL}")
        guard = _require_guard()
        before = guard.status()
        print(f"Budget {before['period']}: ${before['spent_usd']:.4f} spent of ${before['cap_usd']:.2f}")
        try:
            built = run_live(encounters, rewrite=not args.skip_rewrite)
        except BudgetExhausted as exc:
            sys.exit(f"Aborted, nothing written: {exc}")
        after = guard.status()
        print(f"This run cost ${after['spent_usd'] - before['spent_usd']:.4f}; "
              f"${after['remaining_usd']:.4f} of the ${after['cap_usd']:.2f} budget left")
    else:
        print("OFFLINE mode: seeded LLM findings + real rule engine + real verifier")
        built = run_offline(encounters)
    validate(built, strict_seeded=not live)

    doc = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "source": "live" if live else "seeded",
            "generator_model": (GENERATOR_MODEL if live and not args.skip_rewrite else None),
            "audit_model": AUDIT_MODEL if live else None,
            "fee_schedule_note": "Illustrative 2026 Medicare-like rates, not a real fee schedule",
        },
        "encounters": built,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=2) + "\n")
    print(f"Wrote {len(built)} encounters -> {args.out}")
    for e in built:
        fs = e["baseline_audit"]["findings"]
        tags = ", ".join(f"{f.get('rule_id') or 'LLM'}:{f['category']}@{f['confidence']}{'' if f['quote_verified'] else '(unverified)'}" for f in fs) or "-"
        print(f"  {e['encounter_id']:<22} {e['specialty']:<18} {e['ground_truth']['category']:<28} {tags}")


if __name__ == "__main__":
    main()
