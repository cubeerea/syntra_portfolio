# Cost controls

The Anthropic Console's spend limit covers a whole organization. So this project enforces its own **$7.00/month** cap in code, in `backend/spend_guard.py`.

## Spend cap

- **Reserve, call, settle.**
  - *Reserve:* before each Claude call, the guard atomically reserves the worst-case cost. That is about 3 characters per token for the input, plus the full `max_tokens` of output at list price. The reservation is refused if it would push the month past the cap.
  - *Settle:* after the call, the reservation is replaced by the exact cost from `response.usage`, priced for whichever model actually served it.
  - *On failure:* a 4xx error releases the reservation. A timeout or 5xx error keeps it, because the call may have been billed.
- **Fails closed.** On Lambda, the ledger is a DynamoDB table (always-free tier). It is shared by all containers and survives cold starts. If the table is missing or unreachable, the LLM stage is refused.
- **Degrades gracefully.** Once the cap is hit, the API still returns the rule findings, with `llm_status: "budget_exhausted"`, and the UI explains why.
- **Visible.**
  - `GET /budget` returns this month's spend and remaining budget.
  - Each live audit's latency tooltip shows what that call cost.
- **Local runs.** The local server and `generate_benchmark.py --live` use `.budget/ledger.json`, which git ignores.
  - Set `BUDGET_TABLE` to share the deployed ledger instead.
  - The generator stops without writing anything if the budget runs out partway through a run.

## Rate limits

Every 429 response carries a `Retry-After` header and a `scope`. All limits can be overridden through environment variables.

| Scope | Default | Counted |
|---|---|---|
| `ip` | 10 per minute per client | in memory, sliding window |
| `container` | 20 per minute per warm container | in memory, sliding window |
| `global_minute` | 30 per minute | DynamoDB, fixed window |
| `global_day` | 1,000 per day | DynamoDB, fixed window |

Under all of these, Lambda reserved concurrency of 2 caps how many requests run at once.

The checks run in a fixed order: size check, then rate limits, then JSON parsing. Junk requests therefore use up rate-limit slots without ever reaching the LLM.

## Limits of this design

- The `ip` and `container` limits are counted in memory, so each warm container keeps its own count. With 2 containers, one client can get up to 20 requests a minute. The global DynamoDB windows still bound the total.
- If DynamoDB is unreachable, the global rate limits **fail open**. The budget **fails closed**.
- The cap only meters calls made through this backend. A leaked API key bypasses it entirely. Use a dedicated key you can revoke.
