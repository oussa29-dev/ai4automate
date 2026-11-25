"""Supervision: every step, LLM call, tool call and decision is appended to a JSONL trace.

The trace is what `python -m email_agent report` aggregates (volumes, autonomy rate,
latency per step, tokens). It is kept deliberately simple so it can later be exported
to OpenTelemetry or a metrics backend.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class Tracer:
    def __init__(self, path: Path, run_id: str | None = None):
        self.path = path
        self.run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self._lock = threading.Lock()
        self.email_id: str | None = None

    def event(self, kind: str, **fields: Any) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run": self.run_id,
            "email": self.email_id,
            "kind": kind,
            **fields,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    @contextmanager
    def span(self, kind: str, **fields: Any) -> Iterator[dict[str, Any]]:
        """Time a block; anything put into the yielded dict is added to the event."""
        extra: dict[str, Any] = {}
        start = time.perf_counter()
        ok = True
        try:
            yield extra
        except BaseException as exc:  # noqa: BLE001 - re-raised, only recorded here
            # LangGraph uses an exception to pause on interrupt(); that is not an error.
            if type(exc).__name__ == "GraphInterrupt":
                extra.setdefault("paused", True)
            else:
                ok = False
                extra["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.event(kind, ok=ok, ms=round((time.perf_counter() - start) * 1000, 1), **fields, **extra)


class NullTracer(Tracer):
    def __init__(self) -> None:  # noqa: D107 - no file
        self.run_id = "none"
        self.email_id = None

    def event(self, kind: str, **fields: Any) -> None:
        return None


def summarize(trace_path: Path) -> dict[str, Any]:
    """Aggregate a trace file into the figures shown by the `report` command."""
    if not trace_path.is_file():
        return {}
    outcomes: dict[str, str] = {}
    step_ms: dict[str, list[float]] = defaultdict(list)
    llm_calls = 0
    tokens_in = tokens_out = 0
    tool_calls: Counter[str] = Counter()
    categories: dict[str, str] = {}
    routes: dict[str, str] = {}
    human: Counter[str] = Counter()
    errors = 0
    runs = set()
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        runs.add(ev.get("run"))
        kind = ev.get("kind")
        if not ev.get("ok", True):
            errors += 1
        if kind == "step":
            if not ev.get("paused"):
                step_ms[ev["step"]].append(ev["ms"])
            if ev["step"] == "triage" and ev.get("category"):
                categories[ev["email"]] = ev["category"]
        elif kind == "llm":
            llm_calls += 1
            tokens_in += ev.get("input_tokens") or 0
            tokens_out += ev.get("output_tokens") or 0
        elif kind == "tool":
            tool_calls[ev["tool"]] += 1
        elif kind == "decision":
            routes[ev["email"]] = ev.get("route")
        elif kind == "human":
            human[ev.get("action")] += 1
        elif kind == "outcome":
            outcomes[ev["email"]] = ev.get("label")
    return {
        "runs": len(runs),
        "emails": len(outcomes),
        "outcomes": dict(Counter(outcomes.values())),
        "categories": dict(Counter(categories.values())),
        "routes": dict(Counter(routes.values())),
        "human_actions": dict(human),
        "llm_calls": llm_calls,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tool_calls": dict(tool_calls),
        "avg_step_ms": {k: round(sum(v) / len(v), 1) for k, v in step_ms.items()},
        "errors": errors,
    }
