import base64
import json
from types import SimpleNamespace

import pytest

import lambda_handler as lh
from conftest import make_encounter

NOTE = """Subjective:
62-year-old female, established patient, follow-up of type 2 diabetes and hypertension.

Objective:
BP 152/94. A1c 8.9%.

Procedure:
Destruction of premalignant lesion: cryotherapy to 1 actinic keratosis of the scalp.

Assessment/Plan:
1. Type 2 DM with hyperglycemia, uncontrolled, A1c 8.9% - add empagliflozin 10 mg PO daily.
2. Essential hypertension - increase lisinopril to 20 mg PO daily."""


def event(body=None, method="POST", b64=False):
    raw = body if isinstance(body, str) or body is None else json.dumps(body)
    if b64 and raw is not None:
        raw = base64.b64encode(raw.encode()).decode()
    return {"requestContext": {"http": {"method": method}}, "body": raw, "isBase64Encoded": b64}


def enc():
    return make_encounter(NOTE, ["99213", "17000"], ["E11.65", "I10"], enc_id="ENC-901-TEST")


def call(ev):
    r = lh.lambda_handler(ev, None)
    return r["statusCode"], (json.loads(r["body"]) if r["body"] else None), r["headers"]


def test_ok_without_key_returns_rule_findings_and_skips_llm():
    status, body, headers = call(event({"encounter": enc()}))
    assert status == 200
    assert body["llm_status"] == "skipped_no_key" and body["llm_error"] is None
    assert body["model"] == "claude-haiku-5-5" and body["encounter_id"] == "ENC-901-TEST"
    assert [f["rule_id"] for f in body["findings"]] == ["R1"]
    assert set(body["stage_timings_ms"]) == {"rules", "llm", "verify"}
    assert isinstance(body["latency_ms"], int)
    assert not any(k.lower().startswith("access-control") for k in headers)


def test_ground_truth_and_baseline_are_ignored():
    e = enc()
    e["ground_truth"] = {"has_error": True}
    e["baseline_audit"] = {"findings": [{"bogus": True}]}
    status, body, _ = call(event({"encounter": e}))
    assert status == 200 and [f["rule_id"] for f in body["findings"]] == ["R1"]


def test_base64_body_supported():
    status, body, _ = call(event({"encounter": enc()}, b64=True))
    assert status == 200 and body["findings"]


@pytest.mark.parametrize("body", ["{not json", "", json.dumps({"enc": {}}), json.dumps([1, 2]),
                                  json.dumps({"encounter": {"soap_note": 5}}),
                                  json.dumps({"encounter": {"soap_note": "x", "cpt_codes": "99213"}})])
def test_400_for_bad_json_or_missing_encounter(body):
    status, payload, _ = call(event(body))
    assert status == 400 and "error" in payload


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH"])
def test_405_for_non_post(method):
    status, payload, _ = call(event({"encounter": enc()}, method=method))
    assert status == 405 and payload["error"] == "method_not_allowed"


def test_options_preflight_is_204_without_cors_headers():
    r = lh.lambda_handler(event(None, method="OPTIONS"), None)
    assert r["statusCode"] == 204 and r["headers"] == {}


def test_413_for_body_over_64kb():
    e = enc()
    e["soap_note"] = NOTE + ("x" * (64 * 1024))
    status, payload, _ = call(event({"encounter": e}))
    assert status == 413 and payload["error"] == "payload_too_large"


def test_429_after_20_requests_per_minute():
    for _ in range(20):
        assert call(event({"encounter": enc()}))[0] == 200
    status, payload, _ = call(event({"encounter": enc()}))
    assert status == 429 and payload["error"] == "rate_limited"


def test_sliding_window_expires():
    for i in range(20):
        assert lh._rate_limited(now=1000.0 + i) is False
    assert lh._rate_limited(now=1030.0) is True
    assert lh._rate_limited(now=1060.5) is False  # first hit (t=1000) has left the window


def test_500_never_leaks_internals(monkeypatch):
    def boom(_):
        raise RuntimeError("secret stack detail")

    monkeypatch.setattr(lh, "audit_encounter", boom)
    status, payload, _ = call(event({"encounter": enc()}))
    assert status == 500 and payload == {"error": "internal_error"}


def test_llm_error_degrades_gracefully(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    class Broken:
        class messages:  # noqa: N801
            @staticmethod
            def create(**_):
                raise ConnectionError("upstream unavailable")

    lh._client = Broken()
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "error"
    assert "ConnectionError" in body["llm_error"] and "Traceback" not in body["llm_error"]
    assert [f["rule_id"] for f in body["findings"]] == ["R1"]


class MockClient:
    """Stands in for anthropic.Anthropic; records the request and returns structured JSON."""

    def __init__(self, payload, stop_reason="end_turn"):
        self.calls = []
        payload_text = json.dumps(payload)
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                return SimpleNamespace(
                    stop_reason=stop_reason,
                    content=[SimpleNamespace(type="thinking", thinking=""),
                             SimpleNamespace(type="text", text=payload_text)],
                )

        self.messages = _Messages()


LLM_PAYLOAD = {"findings": [
    {   # valid, verbatim -> verified; dollars recomputed from the fee schedule (model said 100)
        "category": "EM_UNDERCODING", "severity": "UNDERCODED", "code_affected": "99213",
        "recommended_code": "99214", "recommended_action": "Upgrade CPT 99213 to 99214 (+$112.00)",
        "rationale": "Two chronic illnesses with exacerbation plus Rx management meet Moderate MDM.",
        "verbatim_quote": "2. Essential hypertension - increase lisinopril to 20 mg PO daily.",
        "dollar_impact": 100.0, "confidence": 0.95,
    },
    {   # paraphrased -> unverified, confidence capped at 0.65
        "category": "NEGATION_TRAP", "severity": "COMPLIANCE_RISK", "code_affected": "I10",
        "recommended_code": "", "recommended_action": "Review I10",
        "rationale": "Paraphrased evidence.", "verbatim_quote": "Blood pressure was very high today",
        "dollar_impact": 98.0, "confidence": 0.93,
    },
    {   # duplicates the R1 rule finding -> dropped
        "category": "MODIFIER_25_MISSING", "severity": "DENIAL_RISK", "code_affected": "99213",
        "recommended_code": "", "recommended_action": "Append 25", "rationale": "dup",
        "verbatim_quote": "Destruction of premalignant lesion", "dollar_impact": 98.0, "confidence": 0.9,
    },
]}


def test_mocked_llm_output_is_merged_deduped_and_verified(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    mock = MockClient(LLM_PAYLOAD)
    lh._client = mock
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "ok"

    by_engine = {}
    for f in body["findings"]:
        by_engine.setdefault(f["engine"], []).append(f)
    assert [f["rule_id"] for f in by_engine["RULE_ENGINE"]] == ["R1"]
    llm = by_engine["LLM_SEMANTIC"]
    assert len(llm) == 2  # duplicate of R1 removed
    em, neg = llm
    assert em["finding_id"] == "LLM-ENC-901-0" and em["rule_id"] is None
    assert em["quote_verified"] is True and em["confidence"] == 0.95 and em["dollar_impact"] == 112.00
    assert neg["quote_verified"] is False and neg["confidence"] == 0.65

    # Request shape: Haiku 5.5, JSON-schema structured output, no sampling params, rule findings in prompt.
    [kw] = mock.calls
    assert kw["model"] == "claude-haiku-5-5"
    fmt = kw["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"]["type"] == "object"
    assert "findings" in fmt["schema"]["properties"]
    assert "temperature" not in kw
    user = kw["messages"][0]["content"]
    assert "MODIFIER_25_MISSING" in user and "<soap_note>" in user
    system_text = kw["system"][0]["text"]
    for needle in ("MDM", "Negation", "LCD", "modifier PT"):
        assert needle in system_text


def test_refusal_is_reported_as_llm_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    lh._client = MockClient({"findings": []}, stop_reason="refusal")
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "error" and "refusal" in body["llm_error"]


def test_module_import_does_not_require_anthropic():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(lh))
    top_level = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name.split(".")[0] for n in top_level for a in n.names} | {
        (n.module or "").split(".")[0] for n in top_level if isinstance(n, ast.ImportFrom)}
    assert "anthropic" not in names and "pydantic" not in names
