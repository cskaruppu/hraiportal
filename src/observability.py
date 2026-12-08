"""Observability for the AI assistant: one trace per question, with a span for each step.

Every request records the time spent in each step (guardrails, retrieval, each model call, each tool
call), token usage, the tools called, guardrail outcomes and errors. A trace goes to three places:

1. SQLite (table `traces`), for the AI observability page.
2. One JSON log line on stderr (`hr_portal` logger). It has no question text and no names, so the logs
   hold no personal data and can be shipped to any log platform.
3. Any OpenTelemetry backend (Jaeger, Grafana Tempo, Honeycomb, Datadog, Azure Monitor...) over OTLP
   when OTEL_EXPORTER_OTLP_ENDPOINT is set, using the GenAI semantic conventions (gen_ai.*).
"""

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from src.config import APP_NAME

LOG = logging.getLogger("hr_portal")

# Span kinds, in the order the waterfall legend shows them.
KINDS = {"guardrail": "Guardrail", "retrieval": "Retrieval", "llm": "Model call", "tool": "Tool call"}


def service_name() -> str:
    """OTEL_SERVICE_NAME, or the app name as a slug ("Brightpath People Hub" -> "brightpath-people-hub")."""
    return os.getenv("OTEL_SERVICE_NAME", "").strip() or re.sub(r"[^a-z0-9]+", "-", APP_NAME.lower()).strip("-")


# ---------- structured logs ----------


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """JSON logs on stderr. LOG_LEVEL in .env sets the level (default INFO)."""
    if LOG.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    LOG.addHandler(handler)
    LOG.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    LOG.propagate = False


def log_event(event: str, level: int = logging.INFO, **fields: Any) -> None:
    LOG.log(level, event, extra={"fields": fields})


# ---------- traces and spans ----------


@dataclass
class Span:
    name: str
    kind: str  # one of KINDS
    start_ms: float
    end_ms: float = 0.0
    status: str = "ok"
    attrs: dict = field(default_factory=dict)

    @property
    def duration_ms(self) -> float:
        return max(0.0, self.end_ms - self.start_ms)


class Trace:
    """Timing and usage for one assistant request. Spans can be added from callback threads."""

    def __init__(self, employee_id: str, role: str, model: str = ""):
        self.trace_id = uuid.uuid4().hex  # 32 hex chars, the W3C / OpenTelemetry trace-id format
        self.employee_id, self.role, self.model = employee_id, role, model
        self.started_at = datetime.now().replace(microsecond=0)
        self.start_ns = time.time_ns()
        self._t0 = time.perf_counter()
        self.spans: list[Span] = []
        self.input_tokens = 0
        self.output_tokens = 0
        self._lock = threading.Lock()

    def now_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000

    def add(self, span: Span) -> None:
        with self._lock:
            self.spans.append(span)

    def add_tokens(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens

    @contextmanager
    def span(self, name: str, kind: str, **attrs: Any) -> Iterator[Span]:
        s = Span(name, kind, self.now_ms(), attrs=dict(attrs))
        try:
            yield s
        except Exception as exc:
            s.status = "error"
            s.attrs["error"] = type(exc).__name__
            raise
        finally:
            s.end_ms = self.now_ms()
            self.add(s)

    def total_ms(self, kind: str) -> int:
        return round(sum(s.duration_ms for s in self.spans if s.kind == kind))

    def record(
        self,
        status: str,
        *,
        question: str = "",
        tools: list[str] | None = None,
        guardrails: list[str] | None = None,
        error: str | None = None,
    ) -> dict:
        """The row stored in the traces table. `question` must already be redacted."""
        spans = sorted(self.spans, key=lambda s: s.start_ms)
        return {
            "trace_id": self.trace_id,
            "created_at": self.started_at.isoformat(timespec="seconds"),
            "employee_id": self.employee_id,
            "role": self.role,
            "model": self.model,
            "status": status,
            "latency_ms": round(max(self.now_ms(), max((s.end_ms for s in spans), default=0))),
            "retrieval_ms": self.total_ms("retrieval"),
            "llm_ms": self.total_ms("llm"),
            "tool_ms": self.total_ms("tool"),
            "llm_calls": sum(s.kind == "llm" for s in spans),
            "tools": ",".join(tools or []),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "guardrails": ",".join(dict.fromkeys(guardrails or [])),
            "question": question[:500],
            "error": error,
            "spans": json.dumps([{**asdict(s), "start_ms": round(s.start_ms, 1), "end_ms": round(s.end_ms, 1)}
                                 for s in spans]),
        }  # fmt: skip


class SpanRecorder(BaseCallbackHandler):
    """LangChain callback that turns model and tool calls inside the agent into spans."""

    def __init__(self, trace: Trace):
        self.trace = trace
        self._open: dict[uuid.UUID, Span] = {}
        self._tool_runs: set[uuid.UUID] = set()
        self._llm_calls = 0

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs) -> None:
        self._llm_calls += 1
        self._open[run_id] = Span(f"Model call {self._llm_calls}", "llm", self.trace.now_ms(), attrs={})

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        span = self._open.pop(run_id, None)
        if span is None:
            return
        span.end_ms = self.trace.now_ms()
        try:
            message = response.generations[0][0].message
        except (AttributeError, IndexError):
            message = None
        usage = getattr(message, "usage_metadata", None) or {}
        if usage:
            span.attrs["input_tokens"] = usage.get("input_tokens", 0)
            span.attrs["output_tokens"] = usage.get("output_tokens", 0)
            self.trace.add_tokens(usage.get("input_tokens", 0), usage.get("output_tokens", 0))
        if calls := [c["name"] for c in getattr(message, "tool_calls", None) or []]:
            span.attrs["tool_calls"] = calls
        self.trace.add(span)

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._close(run_id, error)

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs) -> None:
        self._tool_runs.add(run_id)
        if parent_run_id in self._tool_runs:
            return  # the MCP call inside a self-service tool: already covered by the outer span
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        self._open[run_id] = Span(name, "tool", self.trace.now_ms(), attrs={"tool": name})

    def on_tool_end(self, output, *, run_id, **kwargs) -> None:
        self._close(run_id)

    def on_tool_error(self, error, *, run_id, **kwargs) -> None:
        self._close(run_id, error)

    def _close(self, run_id, error: BaseException | None = None) -> None:
        span = self._open.pop(run_id, None)
        if span is None:
            return
        span.end_ms = self.trace.now_ms()
        if error is not None:
            span.status = "error"
            span.attrs["error"] = type(error).__name__
        self.trace.add(span)


# ---------- OpenTelemetry export ----------

_otel_lock = threading.Lock()
_otel_tracer: Any = None  # None: not set up yet; False: disabled


def otel_endpoint() -> str:
    return os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()


def _tracer():
    global _otel_tracer
    with _otel_lock:
        if _otel_tracer is None:
            _otel_tracer = False
            if otel_endpoint():
                try:
                    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
                    from opentelemetry.sdk.resources import Resource
                    from opentelemetry.sdk.trace import TracerProvider
                    from opentelemetry.sdk.trace.export import BatchSpanProcessor

                    name = service_name()
                    provider = TracerProvider(resource=Resource.create({"service.name": name}))
                    # The exporter reads OTEL_EXPORTER_OTLP_ENDPOINT / _HEADERS itself.
                    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
                    _otel_tracer = provider.get_tracer("hr_portal.assistant")
                except Exception as exc:  # noqa: BLE001 - telemetry must never break the assistant
                    log_event("otel.disabled", logging.WARNING, error=f"{type(exc).__name__}: {exc}")
        return _otel_tracer or None


def export_otel(trace: Trace, record: dict, tracer: Any = None) -> bool:
    """Send the trace to an OpenTelemetry backend. No employee IDs or question text are sent."""
    tracer = tracer or _tracer()
    if not tracer:
        return False
    from opentelemetry import trace as otel

    from src.config import llm_provider

    root = tracer.start_span(
        "hr_assistant.ask",
        start_time=trace.start_ns,
        attributes={
            "hr.trace_id": record["trace_id"],
            "hr.role": record["role"],
            "hr.status": record["status"],
            "hr.guardrails": record["guardrails"],
            "gen_ai.provider.name": llm_provider(),
            "gen_ai.request.model": record["model"],
            "gen_ai.usage.input_tokens": record["input_tokens"],
            "gen_ai.usage.output_tokens": record["output_tokens"],
        },
    )
    if record["status"] == "error":
        root.set_status(otel.Status(otel.StatusCode.ERROR, record.get("error") or ""))
    ctx = otel.set_span_in_context(root)
    for s in json.loads(record["spans"]):
        attrs: dict[str, Any] = {"hr.span.kind": s["kind"]}
        name = s["name"]
        if s["kind"] == "llm":
            name = f"chat {record['model']}"
            attrs |= {"gen_ai.operation.name": "chat", "gen_ai.request.model": record["model"]}
            attrs |= {f"gen_ai.usage.{k}": v for k, v in s["attrs"].items() if k.endswith("_tokens")}
        elif s["kind"] == "tool":
            name = f"execute_tool {s['name']}"
            attrs |= {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": s["name"]}
        child = tracer.start_span(name, context=ctx, start_time=trace.start_ns + int(s["start_ms"] * 1e6),
                                  attributes=attrs)  # fmt: skip
        if s["status"] == "error":
            child.set_status(otel.Status(otel.StatusCode.ERROR, s["attrs"].get("error", "")))
        child.end(end_time=trace.start_ns + int(s["end_ms"] * 1e6))
    root.end(end_time=trace.start_ns + int(record["latency_ms"] * 1e6))
    return True


def finish(trace: Trace, record: dict) -> None:
    """Store, log and export a finished trace. Telemetry failures are logged, never raised."""
    from src import store

    store.save_trace(record)
    log_event(
        "assistant.request",
        trace_id=record["trace_id"],
        role=record["role"],
        status=record["status"],
        latency_ms=record["latency_ms"],
        llm_calls=record["llm_calls"],
        input_tokens=record["input_tokens"],
        output_tokens=record["output_tokens"],
        tools=record["tools"],
        guardrails=record["guardrails"],
        error=record["error"],
    )
    try:
        export_otel(trace, record)
    except Exception as exc:  # noqa: BLE001 - telemetry must never break the assistant
        log_event("otel.export_failed", logging.WARNING, error=f"{type(exc).__name__}: {exc}")


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (pct in 0..100); 0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = min(len(ordered), max(1, math.ceil(pct / 100 * len(ordered))))
    return float(ordered[rank - 1])
