"""Two independent, exact cloud connections. Only the parent publishes results."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from jaeger_models.invocation import complete_model

from ..room_connections import connection_info
from .turn_model_router import guard_with_preflight


def first_pass(rt, jobs, history, stopped):
    prepared = []
    for member, requested, system in jobs:
        if stopped():
            raise InterruptedError
        model = rt._build_active_model(
            explicit_model_id=requested, allow_fallback=False
        )
        model = guard_with_preflight(
            rt,
            model,
            is_autonomous=False,
            allow_local_fallback=False,
            allow_provider_failover=False,
        )
        base = getattr(model, "active_model", getattr(model, "primary", model))
        resolved = getattr(base, "model_id", "") or getattr(base, "name", "")
        if resolved != requested:
            raise ValueError("Room model unavailable or changed")
        messages = [
            {"role": "system", "content": system},
            *[dict(row) for row in history],
        ]
        prepared.append((member.member_id, requested, model, messages))

    def run(requested, model, messages):
        if stopped():
            raise InterruptedError
        response = complete_model(model, messages, max_tokens=480, temperature=0.6)
        if not str(response.get("content") or "").strip():
            raise ValueError("Empty room response")
        served = str(response.get("served_model") or response.get("model") or "")
        if ":" in served and served.partition(":")[0] != requested.partition(":")[0]:
            raise ValueError("Unexpected response connection")
        return response, {
            "requested_model": requested,
            "served_model": served or None,
            **connection_info(requested),
        }

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="room") as pool:
        calls = {
            key: pool.submit(copy_context().run, run, mid, model, messages)
            for key, mid, model, messages in prepared
        }
        return {key: call.result() for key, call in calls.items()}
