"""Budget cap and rate-limit tests: pricing, reserve/settle, fail-closed, stores, handler wiring."""

import json
import threading
from types import SimpleNamespace

import pytest

import lambda_handler as lh
import spend_guard as sg
from conftest import make_encounter
from test_handler import LLM_PAYLOAD, NOTE, call, event


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------
def test_cost_from_usage_haiku():
    usage = SimpleNamespace(input_tokens=3000, output_tokens=600,
                            cache_creation_input_tokens=0, cache_read_input_tokens=0)
    # 3000 * 0.10/M + 600 * 0.50/M = 0.0003 + 0.0003
    assert sg.cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0006)


def test_cost_counts_cache_tokens_and_accepts_dicts():
    usage = {"input_tokens": 100, "output_tokens": 0,
             "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 2000}
    assert sg.cost_usd("claude-sonnet-5-5", usage) == pytest.approx((100 * 2 + 1000 * 2.5 + 2000 * 0.10) / 1e6)


def test_haiku_long_context_tier():
    usage = {"input_tokens": 150_000, "output_tokens": 0}
    assert sg.cost_usd("claude-haiku-5-5", usage) == pytest.approx(150_000 * 0.50 / 1e6)


def test_unknown_model_priced_conservatively():
    usage = {"input_tokens": 1000, "output_tokens": 1000}
    assert sg.cost_usd("claude-mystery-9", usage) > sg.cost_usd("claude-opus-5-5", usage)
    assert sg.cost_usd("anthropic.claude-haiku-5-5", usage) == sg.cost_usd("claude-haiku-5-5", usage)


def test_estimate_is_worst_case():
    est = sg.estimate_usd("claude-haiku-5-5", input_chars=12_000, max_tokens=4096)
    realistic = sg.cost_usd("claude-haiku-5-5", {"input_tokens": 3000, "output_tokens": 800})
    assert est > realistic


# ---------------------------------------------------------------------------
# Guard semantics
# ---------------------------------------------------------------------------
def test_reserve_settle_and_cap():
    g = sg.SpendGuard(sg.MemoryStore(), cap_usd=0.01)
    r1 = g.reserve(0.004)
    r2 = g.reserve(0.004)
    assert r1 and r2
    assert g.reserve(0.004) is None  # 0.012 would exceed 0.01
    g.settle(r1, 0.001)  # actual far below reservation -> headroom returns
    assert g.status()["committed_usd"] == pytest.approx(0.005)
    assert g.reserve(0.004) is not None
    s = g.status()
    assert s["spent_usd"] == pytest.approx(0.001) and s["llm_calls"] == 1


def test_unknown_actual_keeps_full_reservation():
    g = sg.SpendGuard(sg.MemoryStore(), cap_usd=1.0)
    r = g.reserve(0.25)
    g.settle(r, None)
    assert g.status()["spent_usd"] == pytest.approx(0.25)


def test_budget_resets_each_month():
    t = {"now": 1_798_675_200.0}  # 2026-12-31T00:00:00Z
    g = sg.SpendGuard(sg.MemoryStore(), cap_usd=0.01, clock=lambda: t["now"])
    assert g.reserve(0.01) and g.reserve(0.001) is None
    t["now"] += 2 * 86_400  # 2027-01-02
    assert g.period() == "2027-01" and g.reserve(0.01) is not None


def test_concurrent_reservations_never_exceed_cap(tmp_path):
    g = sg.SpendGuard(sg.FileStore(tmp_path / "ledger.json"), cap_usd=0.05)
    granted = []

    def worker():
        for _ in range(10):
            if g.reserve(0.001):
                granted.append(1)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(granted) == 50
    assert g.status()["committed_usd"] == pytest.approx(0.05)


def test_file_store_persists_across_instances(tmp_path):
    path = tmp_path / "ledger.json"
    sg.SpendGuard(sg.FileStore(path), 7.0).settle(sg.SpendGuard(sg.FileStore(path), 7.0).reserve(0.5), 0.1)
    assert sg.SpendGuard(sg.FileStore(path), 7.0).status()["spent_usd"] == pytest.approx(0.1)


def test_file_store_corruption_fails_closed(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("{not json")
    with pytest.raises(sg.LedgerUnavailable):
        sg.SpendGuard(sg.FileStore(path), 7.0).reserve(0.01)


def test_store_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BUDGET_FILE", str(tmp_path / "l.json"))
    assert isinstance(sg.store_from_env(), sg.FileStore)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "fn")
    monkeypatch.delenv("BUDGET_FILE")
    assert sg.store_from_env() is None  # no ephemeral /tmp ledger on Lambda


def test_load_dotenv_does_not_override(monkeypatch, tmp_path):
    f = tmp_path / ".env"
    f.write_text('# comment\nexport FOO_A="quoted"\nFOO_B=plain\nBUDGET_USD=1.5\n')
    monkeypatch.setenv("FOO_B", "already")
    monkeypatch.delenv("FOO_A", raising=False)
    sg.load_dotenv(f)
    import os
    assert os.environ["FOO_A"] == "quoted" and os.environ["FOO_B"] == "already"
    monkeypatch.delenv("FOO_A")


# ---------------------------------------------------------------------------
# DynamoDB store (fake client that implements the condition semantics used)
# ---------------------------------------------------------------------------
class _CondFail(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeDynamo:
    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeValues, ConditionExpression=None, **_):
        vals = {k: v.get("N") for k, v in ExpressionAttributeValues.items()}
        pk = Key["pk"]["S"]
        with self.lock:
            item = self.items.setdefault(pk, {})
            if ConditionExpression:
                attr = "committed" if "committed" in ConditionExpression else "n"
                op_lt = "< :limit" in ConditionExpression
                if attr in item:
                    cur, lim = int(item[attr]), int(vals[":limit"])
                    if not (cur < lim if op_lt else cur <= lim):
                        raise _CondFail()
            adds = UpdateExpression.split("SET")[0].replace("ADD", "").split(",")
            for part in adds:
                part = part.strip()
                if part:
                    name, ph = part.split()
                    item[name] = int(item.get(name, 0)) + int(vals[ph])
            if "if_not_exists(expires_at" in UpdateExpression:
                item.setdefault("expires_at", int(vals[":exp"]))
            return {"Attributes": {k: {"N": str(v)} for k, v in item.items()}}

    def get_item(self, TableName, Key, ConsistentRead=False):
        item = self.items.get(Key["pk"]["S"])
        return {"Item": {k: {"N": str(v)} for k, v in item.items()}} if item else {}


def test_dynamo_store_reserve_settle_and_cap():
    g = sg.SpendGuard(sg.DynamoStore("t", client=FakeDynamo()), cap_usd=0.01)
    r = g.reserve(0.006)
    assert r and g.reserve(0.006) is None
    g.settle(r, 0.002)
    assert g.reserve(0.006) is not None
    s = g.status()
    assert s["spent_usd"] == pytest.approx(0.002) and s["committed_usd"] == pytest.approx(0.008)


def test_dynamo_store_errors_fail_closed():
    class Down:
        def update_item(self, **_):
            raise ConnectionError("no route")

    with pytest.raises(sg.LedgerUnavailable):
        sg.SpendGuard(sg.DynamoStore("t", client=Down()), 7.0).reserve(0.01)


def test_shared_limiter_minute_and_day_windows():
    t = {"now": 1_800_000_000.0}
    lim = sg.SharedLimiter(sg.DynamoStore("t", client=FakeDynamo()), per_minute=3, per_day=5, clock=lambda: t["now"])
    assert [lim.check() for _ in range(3)] == [None] * 3
    scope, retry = lim.check()
    assert scope == "global_minute" and 1 <= retry <= 60
    t["now"] += 61
    assert lim.check() is None and lim.check() is None  # 5 of 5 daily requests used
    scope, retry = lim.check()
    assert scope == "global_day" and retry > 60  # retry after the UTC day rolls over


# ---------------------------------------------------------------------------
# Handler wiring
# ---------------------------------------------------------------------------
class UsageClient:
    """Mock Anthropic client whose response carries real-looking usage."""

    def __init__(self, payload=LLM_PAYLOAD, in_tok=3000, out_tok=700, raise_exc=None):
        self.calls = 0
        text = json.dumps(payload)
        outer = self

        class _M:
            def create(self, **kw):
                outer.calls += 1
                if raise_exc:
                    raise raise_exc
                return SimpleNamespace(
                    model=kw["model"], stop_reason="end_turn",
                    usage=SimpleNamespace(input_tokens=in_tok, output_tokens=out_tok,
                                          cache_creation_input_tokens=0, cache_read_input_tokens=0),
                    content=[SimpleNamespace(type="text", text=text)])

        self.messages = _M()


def enc():
    return make_encounter(NOTE, ["99213", "17000"], ["E11.65", "I10"], enc_id="ENC-901-TEST")


def test_llm_call_is_metered_at_actual_usage(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    lh._client = UsageClient(in_tok=3000, out_tok=700)
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "ok"
    expected = (3000 * 0.10 + 700 * 0.50) / 1e6
    assert body["budget"]["call_cost_usd"] == pytest.approx(expected)
    assert body["budget"]["spent_usd"] == pytest.approx(expected)
    assert body["budget"]["committed_usd"] == pytest.approx(expected)  # reservation fully released
    assert body["budget"]["cap_usd"] == 7.0


def test_budget_exhausted_degrades_to_rules_only_without_calling_model(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    lh._guard = sg.SpendGuard(sg.MemoryStore(), cap_usd=0.0001)
    client = lh._client = UsageClient()
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "budget_exhausted"
    assert client.calls == 0
    assert [f["rule_id"] for f in body["findings"]] == ["R1"]
    assert "$0.00" in body["llm_error"]


def test_failed_call_keeps_reservation_charged(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    lh._client = UsageClient(raise_exc=TimeoutError("read timeout"))
    status, body, _ = call(event({"encounter": enc()}))
    assert body["llm_status"] == "error"
    assert body["budget"]["spent_usd"] > 0.001  # worst-case estimate retained


def test_lambda_without_ledger_fails_closed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    lh._guard = None
    client = lh._client = UsageClient()
    _, body, _ = call(event({"encounter": enc()}))
    assert body["llm_status"] == "budget_unconfigured" and client.calls == 0


def test_ledger_outage_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    bad = tmp_path / "ledger.json"
    bad.write_text("garbage")
    lh._guard = sg.SpendGuard(sg.FileStore(bad), 7.0)
    client = lh._client = UsageClient()
    status, body, _ = call(event({"encounter": enc()}))
    assert status == 200 and body["llm_status"] == "budget_unavailable" and client.calls == 0


def test_per_ip_limit_with_retry_after():
    def ev(ip):
        e = event({"encounter": enc()})
        e["requestContext"]["http"]["sourceIp"] = ip
        return e

    for _ in range(lh.RATE_LIMIT_PER_IP_PER_MIN):
        assert call(ev("1.2.3.4"))[0] == 200
    status, body, headers = call(ev("1.2.3.4"))
    assert status == 429 and body["scope"] == "ip"
    assert 1 <= int(headers["Retry-After"]) <= 60 and body["retry_after_s"] == int(headers["Retry-After"])
    assert call(ev("5.6.7.8"))[0] == 200  # other clients unaffected


def test_global_minute_limit_spans_containers():
    lh._shared_limiter = sg.SharedLimiter(lh._guard.store, per_minute=3, per_day=100)
    for _ in range(3):
        assert call(event({"encounter": enc()}))[0] == 200
    lh.reset_rate_limiter()  # simulate a different warm container: local windows are empty
    status, body, headers = call(event({"encounter": enc()}))
    assert status == 429 and body["scope"] == "global_minute" and "Retry-After" in headers


def test_get_budget_endpoint():
    ev = {"requestContext": {"http": {"method": "GET", "path": "/budget"}}}
    status, body, _ = call(ev)
    assert status == 200 and body["configured"] is True and body["cap_usd"] == 7.0
    assert body["rate_limits"]["per_ip_per_min"] == lh.RATE_LIMIT_PER_IP_PER_MIN
    assert call({"requestContext": {"http": {"method": "GET", "path": "/"}}})[0] == 405


def test_rejected_4xx_call_releases_reservation(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    class AuthError(Exception):
        status_code = 401

    lh._client = UsageClient(raise_exc=AuthError("invalid x-api-key"))
    _, body, _ = call(event({"encounter": enc()}))
    assert body["llm_status"] == "error"
    assert body["budget"]["spent_usd"] == 0 and body["budget"]["committed_usd"] == 0
