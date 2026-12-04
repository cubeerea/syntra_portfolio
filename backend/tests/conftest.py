import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT / "scripts"))

BENCHMARK = ROOT / "frontend" / "src" / "data" / "benchmark_25.json"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """No real key, fresh rate limiters, client and in-memory $7 ledger for every test."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for var in ("BUDGET_TABLE", "BUDGET_FILE", "BUDGET_USD", "AWS_LAMBDA_FUNCTION_NAME"):
        monkeypatch.delenv(var, raising=False)
    import lambda_handler
    import spend_guard

    lambda_handler.reset_rate_limiter()
    lambda_handler._client = None
    lambda_handler._guard = spend_guard.SpendGuard(spend_guard.MemoryStore(), 7.00)
    lambda_handler._shared_limiter = lambda_handler._UNSET
    yield
    lambda_handler.reset_rate_limiter()
    lambda_handler._client = None
    lambda_handler._guard = lambda_handler._UNSET
    lambda_handler._shared_limiter = lambda_handler._UNSET


def make_encounter(note, cpts, icds=(), enc_id="ENC-900-TEST"):
    lines = []
    for c in cpts:
        code, mods = (c, []) if isinstance(c, str) else c
        lines.append({"code": code, "description": "", "modifiers": list(mods), "units": 1,
                      "billed_usd": __import__("audit_core").fee(code)})
    return {"encounter_id": enc_id, "soap_note": note, "cpt_codes": lines, "icd10_codes": list(icds)}
