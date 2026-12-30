from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
WORKERS_JSON_PATH = BASE_DIR / "data" / "federated_workers.json"
TELEMETRY_LOG_PATH = BASE_DIR / "telemetry_log.jsonl"


@dataclass(frozen=True)
class FederatedWorker:
    worker_id: str
    owner_handle: str
    domain: str  # "writing" | "css" | "pictures"
    thread_id: str
    archetype: str
    traits: dict[str, float]
    base_payout_weight: float
    psychological_profile: dict[str, Any]
    origin_server: str = ""


def load_federated_workers(json_path: Path = WORKERS_JSON_PATH) -> list[FederatedWorker]:
    raw_items = json.loads(json_path.read_text(encoding="utf-8"))
    workers = []
    for item in raw_items:
        # Derive a deterministic federated origin server URL per worker/thread if not explicit
        domain = item["domain"]
        thread_id = item["thread_id"]
        origin = item.get("origin_server") or f"https://{domain}-{thread_id}.fednode.local"
        workers.append(
            FederatedWorker(
                worker_id=item["worker_id"],
                owner_handle=item["owner_handle"],
                domain=domain,
                thread_id=thread_id,
                archetype=item["archetype"],
                traits=item["traits"],
                base_payout_weight=float(item["base_payout_weight"]),
                psychological_profile=item["psychological_profile"],
                origin_server=origin,
            )
        )
    return workers


FEDERATED_WORKERS: list[FederatedWorker] = load_federated_workers()


def simulate_analyzed_user_engagement(rng: random.Random) -> dict[str, Any]:
    """
    Simulates analyzed user engagement as a given input via randomization.
    Determines which domain/worker archetypes are carrying the team for this project.
    """
    domain_engagement = {
        "writing": round(rng.uniform(0.10, 1.00), 3),
        "css": round(rng.uniform(0.10, 1.00), 3),
        "pictures": round(rng.uniform(0.10, 1.00), 3),
    }
    raw_total = sum(domain_engagement.values()) or 1.0
    domain_carry_weights = {
        k: round(v / raw_total, 4) for k, v in domain_engagement.items()
    }
    dominant_domain = max(domain_carry_weights, key=domain_carry_weights.get)

    return {
        "engagement_session_id": f"eng_{uuid.uuid4().hex[:10]}",
        "source": "randomized_engagement_stub (treated as given)",
        "dwell_seconds_estimate": rng.randint(18, 420),
        "scroll_depth_ratio": round(rng.uniform(0.25, 1.00), 3),
        "interaction_velocity": round(rng.uniform(0.10, 0.98), 3),
        "domain_engagement_scores": domain_engagement,
        "domain_carry_weights": domain_carry_weights,
        "dominant_domain": dominant_domain,
    }


def select_team_with_carry_weights(
    engagement: dict[str, Any],
    rng: random.Random,
) -> list[dict[str, Any]]:
    """
    Selects 1 worker thread per domain (from 5 threads each) and computes
    exact team-carry weights driven by the simulated analyzed engagement.
    """
    team = []
    for domain in ("writing", "css", "pictures"):
        candidates = [w for w in FEDERATED_WORKERS if w.domain == domain]
        chosen = rng.choice(candidates)
        carry_weight = engagement["domain_carry_weights"][domain]
        effective_weight = round(carry_weight * chosen.base_payout_weight, 4)
        team.append(
            {
                "worker": chosen,
                "domain": domain,
                "carry_weight": carry_weight,
                "effective_weight": effective_weight,
            }
        )

    eff_sum = sum(m["effective_weight"] for m in team) or 1.0
    for m in team:
        m["normalized_carry_share"] = round(m["effective_weight"] / eff_sum, 4)

    team.sort(key=lambda m: m["normalized_carry_share"], reverse=True)
    for rank, m in enumerate(team, start=1):
        m["carry_rank"] = rank
        m["role_status"] = (
            "CARRYING_THE_TEAM"
            if rank == 1
            else ("SUPPORTING_LEAD" if rank == 2 else "SPECIALIST_CONTRIBUTOR")
        )
    return team


def analyze_banner_ad_split(
    request_id: str,
    engagement: dict[str, Any],
    team: list[dict[str, Any]],
    total_payout_cents: int = 100,
    orchestrator_fee_pct: float = 0.05,
) -> dict[str, Any]:
    """
    Performs the full financial/attribution analysis for splitting a fake banner ad
    across the specific federated origin servers that fulfilled this site request.
    Returns both the human-readable analysis summary and the machine-readable
    payout instructions to communicate back to the central/federated server.
    """
    orchestrator_fee_cents = int(round(total_payout_cents * orchestrator_fee_pct))
    distributable_pool_cents = max(0, total_payout_cents - orchestrator_fee_cents)

    server_allocations = []
    allocated_so_far = 0
    for idx, m in enumerate(team):
        w: FederatedWorker = m["worker"]
        share = m["normalized_carry_share"]
        if idx < len(team) - 1:
            cents = int(round(distributable_pool_cents * share))
            allocated_so_far += cents
        else:
            cents = max(0, distributable_pool_cents - allocated_so_far)

        server_allocations.append(
            {
                "origin_server": w.origin_server,
                "domain": w.domain,
                "worker_id": w.worker_id,
                "thread_id": w.thread_id,
                "owner_handle": w.owner_handle,
                "carry_rank": m["carry_rank"],
                "role_status": m["role_status"],
                "raw_engagement_score": engagement["domain_engagement_scores"][w.domain],
                "base_payout_weight": w.base_payout_weight,
                "effective_weight": m["effective_weight"],
                "normalized_carry_share": share,
                "payout_cents": cents,
                "payout_usd": round(cents / 100.0, 4),
            }
        )

    return {
        "analysis_version": "1.0",
        "request_id": request_id,
        "gross_banner_ad_cents": total_payout_cents,
        "orchestrator_fee_pct": orchestrator_fee_pct,
        "orchestrator_fee_cents": orchestrator_fee_cents,
        "distributable_pool_cents": distributable_pool_cents,
        "servers_used_count": len(server_allocations),
        "funding_distribution_formula": "payout_i = floor_or_residual(distributable_pool * (engagement_weight_i * base_weight_i) / sum(effective_weights))",
        "server_allocations": server_allocations,
        "server_callback_payload": {
            "callback_endpoint": "/api/telemetry/payout-ack",
            "request_id": request_id,
            "engagement_session_id": engagement["engagement_session_id"],
            "servers_used": [
                {
                    "origin_server": a["origin_server"],
                    "worker_id": a["worker_id"],
                    "thread_id": a["thread_id"],
                    "share": a["normalized_carry_share"],
                    "amount_cents": a["payout_cents"],
                }
                for a in server_allocations
            ],
        },
    }


def build_llm_team_prompt(
    project_prompt: str,
    engagement: dict[str, Any],
    team: list[dict[str, Any]],
) -> dict[str, str]:
    system_prompt = (
        "You are a federated multi-persona web production studio. "
        "Generate a cohesive website specification (copy, CSS design system, and hero visual spec) "
        "as if the assigned team of human-backed worker agents actually built it together. "
        "Strictly honor each worker's psychological profile—their Big Five traits, cognitive style, "
        "collaboration tendencies, stress response, aesthetic ethos, and blind spots. "
        "Weight creative authority proportionally to each worker's 'normalized_carry_share', "
        "which comes from analyzed user engagement. Let the worker marked CARRYING_THE_TEAM "
        "dominate the overall voice and structure while still weaving in the others. "
        "Return valid JSON with keys: writing, css, pictures, team_dynamic_notes."
    )

    member_blocks = []
    for m in team:
        w: FederatedWorker = m["worker"]
        p = w.psychological_profile
        block = (
            f"### [{m['role_status']} | Rank #{m['carry_rank']} | Carry Share: {m['normalized_carry_share']*100:.1f}%]\n"
            f"- Domain: {w.domain} | Thread: {w.thread_id} | Server: {w.origin_server} | Handle: {w.owner_handle} | Archetype: {w.archetype}\n"
            f"- Big Five (OCEAN): {json.dumps(p['big_five'])}\n"
            f"- Cognitive Style: {p['cognitive_style']}\n"
            f"- Collaboration Tendency: {p['collaboration_tendency']}\n"
            f"- Stress Response: {p['stress_response']}\n"
            f"- Communication Register: {p['communication_register']}\n"
            f"- Aesthetic Ethos: {p['aesthetic_ethos']}\n"
            f"- Blind Spot: {p['blind_spot']}"
        )
        member_blocks.append(block)

    user_prompt = (
        f"## Project Brief\n{project_prompt}\n\n"
        f"## Analyzed User Engagement (Given / Simulated)\n"
        f"- Dwell Estimate: {engagement['dwell_seconds_estimate']}s\n"
        f"- Scroll Depth: {engagement['scroll_depth_ratio']}\n"
        f"- Interaction Velocity: {engagement['interaction_velocity']}\n"
        f"- Dominant Domain Carrying Project: {engagement['dominant_domain']}\n\n"
        f"## Assigned Worker Team & Full Psychological Profiles\n\n"
        + "\n\n".join(member_blocks)
    )

    return {"system_prompt": system_prompt, "user_prompt": user_prompt}


def call_llm_if_configured(prompts: dict[str, str]) -> dict[str, Any]:
    api_url = os.environ.get("LLM_API_URL", "").strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "gemma4:latest").strip()

    if not api_url:
        return {
            "status": "dry_run_no_llm_configured",
            "hint": "Set LLM_API_URL (and optionally LLM_API_KEY, LLM_MODEL) to invoke a live model.",
            "output": None,
        }

    payload = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": prompts["system_prompt"]},
                {"role": "user", "content": prompts["user_prompt"]},
            ],
            "temperature": 0.7,
        }
    ).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(api_url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return {"status": "llm_completed", "model": model, "output": body}
    except urllib.error.URLError as exc:
        return {"status": "llm_error", "error": str(exc), "output": None}


def build_banner_telemetry(
    request_id: str,
    engagement: dict[str, Any],
    split_analysis: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    timestamp = datetime.now(timezone.utc).isoformat()
    events = []
    for a in split_analysis["server_allocations"]:
        events.append(
            {
                "event_id": f"tel_{uuid.uuid4().hex[:12]}",
                "timestamp": timestamp,
                "request_id": request_id,
                "engagement_session_id": engagement["engagement_session_id"],
                "origin_server": a["origin_server"],
                "domain": a["domain"],
                "worker_id": a["worker_id"],
                "thread_id": a["thread_id"],
                "owner_handle": a["owner_handle"],
                "carry_rank": a["carry_rank"],
                "role_status": a["role_status"],
                "carry_share": a["normalized_carry_share"],
                "payout_cents": a["payout_cents"],
            }
        )

    with TELEMETRY_LOG_PATH.open("a", encoding="utf-8") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")

    banner = {
        "ad_slot_id": "banner_top_728x90_sim",
        "gross_payout_cents": split_analysis["gross_banner_ad_cents"],
        "orchestrator_fee_cents": split_analysis["orchestrator_fee_cents"],
        "distributable_pool_cents": split_analysis["distributable_pool_cents"],
        "granular_splits": split_analysis["server_allocations"],
        "telemetry_endpoint": "/api/telemetry",
        "payout_callback_endpoint": "/api/telemetry/payout-ack",
    }
    return banner, events


def handle_generate_request(
    project_prompt: str = "Build an independent developer landing page with clear technical voice and strong visual identity.",
    seed: int | None = None,
    payout_cents: int = 100,
    orchestrator_fee_pct: float = 0.05,
) -> dict[str, Any]:
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    request_id = f"req_{uuid.uuid4().hex[:12]}"

    engagement = simulate_analyzed_user_engagement(rng)
    team = select_team_with_carry_weights(engagement, rng)
    split_analysis = analyze_banner_ad_split(
        request_id=request_id,
        engagement=engagement,
        team=team,
        total_payout_cents=payout_cents,
        orchestrator_fee_pct=orchestrator_fee_pct,
    )
    prompts = build_llm_team_prompt(project_prompt, engagement, team)
    llm_result = call_llm_if_configured(prompts)
    banner, telemetry_events = build_banner_telemetry(request_id, engagement, split_analysis)

    return {
        "request_id": request_id,
        "project_prompt": project_prompt,
        "analyzed_engagement": engagement,
        "team_carry_assignment": [
            {
                "carry_rank": m["carry_rank"],
                "role_status": m["role_status"],
                "normalized_carry_share": m["normalized_carry_share"],
                "worker_id": m["worker"].worker_id,
                "owner_handle": m["worker"].owner_handle,
                "origin_server": m["worker"].origin_server,
                "domain": m["worker"].domain,
                "thread_id": m["worker"].thread_id,
                "archetype": m["worker"].archetype,
                "psychological_profile": m["worker"].psychological_profile,
            }
            for m in team
        ],
        "banner_ad_split_analysis": split_analysis,
        "llm_prompts": prompts,
        "llm_result": llm_result,
        "banner_ad": banner,
        "telemetry_events_logged": len(telemetry_events),
    }


def aggregate_telemetry_by_server() -> dict[str, Any]:
    """Reads telemetry_log.jsonl and aggregates total funding owed per federated origin server."""
    if not TELEMETRY_LOG_PATH.exists():
        return {"total_events": 0, "total_payout_cents": 0, "servers": {}}

    servers: dict[str, dict[str, Any]] = {}
    total_cents = 0
    lines = [ln for ln in TELEMETRY_LOG_PATH.read_text(encoding="utf-8").strip().splitlines() if ln.strip()]
    for ln in lines:
        ev = json.loads(ln)
        origin = ev.get("origin_server", "unknown")
        cents = int(ev.get("payout_cents", 0))
        total_cents += cents
        if origin not in servers:
            servers[origin] = {
                "origin_server": origin,
                "domain": ev.get("domain"),
                "worker_id": ev.get("worker_id"),
                "owner_handle": ev.get("owner_handle"),
                "requests_served": 0,
                "times_carried_team": 0,
                "total_payout_cents": 0,
            }
        entry = servers[origin]
        entry["requests_served"] += 1
        if ev.get("role_status") == "CARRYING_THE_TEAM":
            entry["times_carried_team"] += 1
        entry["total_payout_cents"] += cents

    return {
        "total_events": len(lines),
        "total_payout_cents": total_cents,
        "servers": servers,
    }


class FederatedLLMHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/generate":
            self._send_json(200, handle_generate_request())
            return

        if parsed.path == "/api/workers":
            grouped: dict[str, list[dict[str, Any]]] = {"writing": [], "css": [], "pictures": []}
            for w in FEDERATED_WORKERS:
                grouped[w.domain].append(
                    {
                        "worker_id": w.worker_id,
                        "owner_handle": w.owner_handle,
                        "origin_server": w.origin_server,
                        "thread_id": w.thread_id,
                        "archetype": w.archetype,
                        "traits": w.traits,
                        "base_payout_weight": w.base_payout_weight,
                        "psychological_profile": w.psychological_profile,
                    }
                )
            self._send_json(200, {"threads_per_domain": 5, "workers": grouped})
            return

        if parsed.path == "/api/telemetry":
            if not TELEMETRY_LOG_PATH.exists():
                self._send_json(200, {"count": 0, "events": []})
                return
            lines = TELEMETRY_LOG_PATH.read_text(encoding="utf-8").strip().splitlines()
            self._send_json(200, {"count": len(lines), "events": [json.loads(line) for line in lines if line.strip()]})
            return

        if parsed.path == "/api/telemetry/payout-summary":
            self._send_json(200, aggregate_telemetry_by_server())
            return

        self._send_json(
            404,
            {
                "error": "Not found",
                "endpoints": [
                    "GET /api/generate",
                    "POST /api/generate",
                    "GET /api/workers",
                    "GET /api/telemetry",
                    "GET /api/telemetry/payout-summary",
                    "POST /api/telemetry/payout-ack",
                ],
            },
        )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        content_length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_length) if content_length > 0 else b"{}"
        try:
            data = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON payload"})
            return

        if parsed.path == "/api/generate":
            prompt = data.get("project_prompt", "Build an independent developer landing page.")
            seed = data.get("seed")
            payout_cents = int(data.get("payout_cents", 100))
            fee_pct = float(data.get("orchestrator_fee_pct", 0.05))
            self._send_json(
                200,
                handle_generate_request(
                    project_prompt=prompt,
                    seed=seed,
                    payout_cents=payout_cents,
                    orchestrator_fee_pct=fee_pct,
                ),
            )
            return

        if parsed.path == "/api/telemetry/payout-ack":
            ack_entry = {
                "ack_id": f"ack_{uuid.uuid4().hex[:10]}",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "received": data,
            }
            with TELEMETRY_LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ack_entry) + "\n")
            self._send_json(202, {"status": "acknowledged", "ack": ack_entry})
            return

        self._send_json(404, {"error": "Not found"})


def run_server(host: str = "127.0.0.1", port: int = 8081) -> None:
    server = ThreadingHTTPServer((host, port), FederatedLLMHandler)
    print(f"Federated LLM backend running at http://{host}:{port}")
    print(
        "Endpoints: GET/POST /api/generate | GET /api/workers | GET /api/telemetry | "
        "GET /api/telemetry/payout-summary | POST /api/telemetry/payout-ack"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    import sys
    if "--serve" in sys.argv:
        run_server()
    else:
        print(json.dumps(handle_generate_request(seed=7), indent=2))
