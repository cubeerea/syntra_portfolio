"""In-code Anthropic spend cap + shared rate limits.

Why this exists: the Anthropic Console's spend limit applies to a whole
organization. This module enforces a per-project monthly budget (default $7.00)
in code, so this demo can never spend more than its own cap, whatever else
the organization runs.

How the budget works (reserve -> call -> settle):
  1. Before each Claude call, *reserve* a worst-case cost: the estimated input
     tokens plus max_tokens of output, at list price. The reservation is an
     atomic conditional increment that fails if committed + reservation > cap,
     so concurrent callers can never jointly overshoot.
  2. After the call, *settle*: replace the reservation with the exact cost
     computed from `response.usage` and the model that actually served it.
  3. If the call raised (timeout, network, 5xx), the full reservation stays
     charged. A failed request may still have been billed, so the guard
     errs toward over-counting, never under-counting.

The guard fails closed. If the ledger is unreachable, or no durable ledger is
configured on Lambda, the LLM stage is refused and the API degrades to
rules-only results.

Stores (all keep money as integer micro-dollars):
  - DynamoStore: one DynamoDB table shared by every Lambda container, survives
    cold starts. Selected when BUDGET_TABLE is set. Uses the boto3 bundled
    with the Lambda runtime.
  - FileStore: a JSON file guarded by an fcntl lock, for local dev and the
    offline generator. Default path: <repo>/.budget/ledger.json.
  - MemoryStore: for tests.
The same stores back the shared fixed-window rate-limit counters.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

MICRO = 1_000_000  # micro-dollars per dollar

# USD per million tokens, from Anthropic list prices (Dec 2026).
# cache_write = 1.25x input (5-minute TTL), cache_read = 0.1x input unless
# Anthropic lists a different number.
PRICING: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.10},
    "claude-sonnet-5": {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.20},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "cache_write": 6.25, "cache_read": 0.50},
    "claude-opus-4-8": {"input": 5.00, "output": 25.00, "cache_write": 6.25, "cache_read": 0.50},
}
# Haiku 5.5 bills prompts over 100K input tokens at a higher rate.
LONG_CONTEXT = {"claude-haiku-5-5": (100_000, {"input": 0.50, "output": 2.50, "cache_write": 0.625, "cache_read": 0.05})}
# A model we don't recognise (e.g. a server-side fallback) is priced at the
# most expensive tier we know about, so the guard over-counts rather than under-counts.
UNKNOWN_MODEL_PRICE = {"input": 10.00, "output": 50.00, "cache_write": 12.50, "cache_read": 1.00}


def _price(model: str | None, input_tokens: int = 0) -> dict[str, float]:
    m = (model or "").strip()
    price = PRICING.get(m)
    if price is None:
        # Tolerate dated/prefixed variants such as "anthropic.claude-haiku-5-5".
        price = next((p for k, p in PRICING.items() if m.endswith(k)), UNKNOWN_MODEL_PRICE)
    long = LONG_CONTEXT.get(m)
    if long and input_tokens > long[0]:
        price = long[1]
    return price


def cost_usd(model: str | None, usage: Any) -> float:
    """Exact cost of one Messages API response from its `usage` block.

    Thinking tokens are already included in output_tokens.
    """
    def get(name: str) -> int:
        v = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        return int(v or 0)

    inp, out = get("input_tokens"), get("output_tokens")
    cw, cr = get("cache_creation_input_tokens"), get("cache_read_input_tokens")
    p = _price(model, inp + cw + cr)
    return (inp * p["input"] + out * p["output"] + cw * p["cache_write"] + cr * p["cache_read"]) / 1e6


def estimate_usd(model: str, input_chars: int, max_tokens: int) -> float:
    """Worst-case reservation. Assumes ~3 chars/token, which over-estimates
    English, and that the full max_tokens of output is generated."""
    est_in = input_chars // 3 + 64
    p = _price(model, est_in)
    return (est_in * p["input"] + max_tokens * p["output"]) / 1e6


def to_micros(usd: float) -> int:
    return int(round(usd * MICRO))


# ---------------------------------------------------------------------------
# Stores
# ---------------------------------------------------------------------------
class LedgerUnavailable(RuntimeError):
    """The durable ledger could not be read or written; callers must fail closed."""


class _DictStore:
    """Shared logic for stores whose state is a JSON-able dict."""

    def _transact(self, fn: Callable[[dict], Any]) -> Any:  # pragma: no cover - abstract
        raise NotImplementedError

    @staticmethod
    def _bucket(state: dict, period: str) -> dict:
        return state.setdefault("budget", {}).setdefault(period, {"committed": 0, "spent": 0, "calls": 0})

    def reserve(self, period: str, amount: int, cap: int) -> int | None:
        def fn(state: dict):
            b = self._bucket(state, period)
            if b["committed"] + amount > cap:
                return None
            b["committed"] += amount
            return b["committed"]
        return self._transact(fn)

    def settle(self, period: str, delta_committed: int, actual: int) -> None:
        def fn(state: dict):
            b = self._bucket(state, period)
            b["committed"] += delta_committed
            b["spent"] += actual
            b["calls"] += 1
        self._transact(fn)

    def get(self, period: str) -> dict:
        return self._transact(lambda state: dict(self._bucket(state, period)))

    def hit(self, key: str, limit: int, expires_at: float, now: float) -> bool:
        def fn(state: dict):
            windows = state.setdefault("windows", {})
            for k in [k for k, w in windows.items() if w["expires_at"] <= now]:
                del windows[k]
            w = windows.setdefault(key, {"n": 0, "expires_at": expires_at})
            if w["n"] >= limit:
                return False
            w["n"] += 1
            return True
        return self._transact(fn)


class MemoryStore(_DictStore):
    def __init__(self) -> None:
        self._state: dict = {}
        self._lock = threading.Lock()

    def _transact(self, fn):
        with self._lock:
            return fn(self._state)


class FileStore(_DictStore):
    """JSON file + exclusive fcntl lock, so it is safe across processes on one machine."""

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _transact(self, fn):
        import fcntl

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, open(self.path.with_suffix(".lock"), "a+") as lockf:
                fcntl.flock(lockf, fcntl.LOCK_EX)
                try:
                    state = json.loads(self.path.read_text()) if self.path.exists() else {}
                    result = fn(state)
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
                    os.replace(tmp, self.path)
                    return result
                finally:
                    fcntl.flock(lockf, fcntl.LOCK_UN)
        except (OSError, ValueError) as exc:
            raise LedgerUnavailable(f"file ledger {self.path}: {exc}") from exc


class DynamoStore:
    """One DynamoDB table (partition key `pk`, string). TTL attribute: `expires_at`.

    Budget item: pk="budget#<period>", numeric attributes committed/spent/calls (micro-dollars).
    Window item: pk="rl#<key>", numeric n, expires_at (epoch seconds; DynamoDB TTL cleans up).
    Every write is a single atomic UpdateItem, so concurrent containers can't race.
    """

    def __init__(self, table: str, client: Any = None) -> None:
        self.table = table
        if client is None:
            import boto3  # bundled with the AWS Lambda Python runtime
            from botocore.config import Config

            client = boto3.client("dynamodb", config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 2}))
        self.client = client

    @staticmethod
    def _conditional_failed(exc: Exception) -> bool:
        return getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException"

    def _update(self, **kwargs) -> dict | None:
        try:
            return self.client.update_item(TableName=self.table, **kwargs)
        except Exception as exc:
            if self._conditional_failed(exc):
                return None
            raise LedgerUnavailable(f"dynamodb {self.table}: {type(exc).__name__}") from exc

    def reserve(self, period: str, amount: int, cap: int) -> int | None:
        res = self._update(
            Key={"pk": {"S": f"budget#{period}"}},
            UpdateExpression="ADD committed :amt",
            ConditionExpression="attribute_not_exists(committed) OR committed <= :limit",
            ExpressionAttributeValues={":amt": {"N": str(amount)}, ":limit": {"N": str(cap - amount)}},
            ReturnValues="UPDATED_NEW",
        )
        return None if res is None else int(res["Attributes"]["committed"]["N"])

    def settle(self, period: str, delta_committed: int, actual: int) -> None:
        self._update(
            Key={"pk": {"S": f"budget#{period}"}},
            UpdateExpression="ADD committed :d, spent :a, calls :one",
            ExpressionAttributeValues={":d": {"N": str(delta_committed)}, ":a": {"N": str(actual)}, ":one": {"N": "1"}},
        )

    def get(self, period: str) -> dict:
        try:
            item = self.client.get_item(TableName=self.table, Key={"pk": {"S": f"budget#{period}"}},
                                        ConsistentRead=True).get("Item") or {}
        except Exception as exc:
            raise LedgerUnavailable(f"dynamodb {self.table}: {type(exc).__name__}") from exc
        return {k: int(item[k]["N"]) if k in item else 0 for k in ("committed", "spent", "calls")}

    def hit(self, key: str, limit: int, expires_at: float, now: float) -> bool:
        res = self._update(
            Key={"pk": {"S": f"rl#{key}"}},
            UpdateExpression="ADD n :one SET expires_at = if_not_exists(expires_at, :exp)",
            ConditionExpression="attribute_not_exists(n) OR n < :limit",
            ExpressionAttributeValues={":one": {"N": "1"}, ":limit": {"N": str(limit)},
                                       ":exp": {"N": str(int(expires_at))}},
        )
        return res is not None


# ---------------------------------------------------------------------------
# Budget guard
# ---------------------------------------------------------------------------
@dataclass
class Reservation:
    period: str
    amount: int  # micro-dollars


class SpendGuard:
    def __init__(self, store: Any, cap_usd: float, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.cap = to_micros(cap_usd)
        self.clock = clock

    def period(self) -> str:
        """Calendar month in UTC, which is how Anthropic's own spend limits reset."""
        return datetime.fromtimestamp(self.clock(), tz=timezone.utc).strftime("%Y-%m")

    def reserve(self, est_usd: float) -> Reservation | None:
        """Atomically reserve est_usd. Returns None if it would exceed the cap.
        Raises LedgerUnavailable if the ledger is down (callers must fail closed)."""
        period, amount = self.period(), max(1, to_micros(est_usd))
        return None if self.store.reserve(period, amount, self.cap) is None else Reservation(period, amount)

    def settle(self, res: Reservation, actual_usd: float | None) -> None:
        """Swap the reservation for the actual cost. None (unknown) keeps the full reservation."""
        actual = res.amount if actual_usd is None else to_micros(actual_usd)
        self.store.settle(res.period, actual - res.amount, actual)

    def status(self) -> dict:
        period = self.period()
        b = self.store.get(period)
        return {
            "period": period,
            "cap_usd": self.cap / MICRO,
            "spent_usd": round(b["spent"] / MICRO, 6),
            "committed_usd": round(b["committed"] / MICRO, 6),
            "remaining_usd": round(max(0, self.cap - b["committed"]) / MICRO, 6),
            "llm_calls": b["calls"],
        }


# ---------------------------------------------------------------------------
# Shared fixed-window rate limits
# ---------------------------------------------------------------------------
class SharedLimiter:
    """Fixed-window counters in the shared store: global per-minute and per-day."""

    def __init__(self, store: Any, per_minute: int, per_day: int, clock: Callable[[], float] = time.time) -> None:
        self.store, self.per_minute, self.per_day, self.clock = store, per_minute, per_day, clock

    def check(self) -> tuple[str, int] | None:
        """Count this request. Returns (scope, retry_after_s) if it is over a limit, else None."""
        now = self.clock()
        for scope, size, limit in (("global_minute", 60, self.per_minute), ("global_day", 86_400, self.per_day)):
            if limit <= 0:
                continue
            window = int(now // size)
            end = (window + 1) * size
            if not self.store.hit(f"{scope}#{window}", limit, end + 60, now):
                return scope, max(1, int(end - now + 0.999))
        return None


# ---------------------------------------------------------------------------
# Construction from the environment
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = REPO_ROOT / ".budget" / "ledger.json"


def store_from_env() -> Any | None:
    """DynamoDB if BUDGET_TABLE is set, else a local file ledger.

    On Lambda with no BUDGET_TABLE this returns None. /tmp doesn't last and
    isn't shared between containers, so a file ledger there would silently
    reset; the caller must refuse LLM calls instead.
    """
    table = os.environ.get("BUDGET_TABLE")
    if table:
        return DynamoStore(table)
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return None
    return FileStore(os.environ.get("BUDGET_FILE") or DEFAULT_LEDGER)


def cap_from_env() -> float:
    return float(os.environ.get("BUDGET_USD", "7.00"))


def load_dotenv(path: str | os.PathLike | None = None) -> None:
    """Minimal .env loader for local runs (KEY=VALUE lines). Never overrides existing env vars."""
    p = Path(path) if path else REPO_ROOT / ".env"
    if not p.is_file():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.removeprefix("export ").partition("=")
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        os.environ.setdefault(key, val)
