# Federated Design LLM Backend

A separate, LLM-dependent companion repository to `federated-design-backend`. It constructs structured prompts so an LLM generates a website **as if specific federated worker agents collaborated on it**, guided by:
1. **Full Psychological Profiles** for each worker (`data/federated_workers.json`): Big Five (OCEAN), cognitive style, collaboration tendencies, stress response, communication register, aesthetic ethos, and blind spots.
2. **Team-Carry Weights**: Derived from **analyzed user engagement** (treated as a given and simulated via randomization in this prototype).
3. **Banner Ad Split Analysis & Server Attribution**: Divvies up a simulated banner ad payout across the exact federated `origin_server` nodes that served the request, reserving a configurable orchestrator fee and emitting a callback payload (`server_callback_payload`) to communicate funding splits back to the server.

## Banner Ad Split Formula
For each request with gross ad value `G` (cents) and orchestrator fee `f` (default `5%`):
- `orchestrator_fee_cents = round(G * f)`
- `distributable_pool_cents = G - orchestrator_fee_cents`
- For each active worker/origin server `i`:
  - `effective_weight_i = engagement_carry_weight_i * base_payout_weight_i`
  - `normalized_carry_share_i = effective_weight_i / sum(effective_weights)`
  - `payout_cents_i = round(distributable_pool_cents * normalized_carry_share_i)` (with exact remainder assigned to the final server so cents always sum to 100%).

## Usage
```bash
# Dry run (prints assembled team, engagement weights, banner split analysis, and full LLM prompt)
python server.py

# Start HTTP server (default port 8081)
python server.py --serve
```

### Endpoints
- `GET /api/generate` / `POST /api/generate` — Accepts `{ "project_prompt": "...", "seed": 42, "payout_cents": 100, "orchestrator_fee_pct": 0.05 }`.
- `GET /api/workers` — Lists all 15 worker threads (5 per domain: `writing`, `css`, `pictures`) with full psychological profiles and `origin_server` URLs.
- `GET /api/telemetry` — Reads recorded telemetry events from `telemetry_log.jsonl`.
- `GET /api/telemetry/payout-summary` — Aggregates total funding owed per federated `origin_server` across all logged requests.
- `POST /api/telemetry/payout-ack` — Accepts payout-split callback acknowledgments from the client or downstream ad server.
