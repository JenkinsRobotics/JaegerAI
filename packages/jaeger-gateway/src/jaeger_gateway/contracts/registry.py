"""Declarative registry for canonical RPC methods, server requests, and events."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from .base import ContractValidationError, Params, Payload, Result


@dataclass(frozen=True)
class RpcMethodSpec:
    name: str
    params: type[Params]
    result: type[Result]
    doc: str = ""


@dataclass(frozen=True)
class ServerRequestSpec:
    name: str
    params: type[Params]
    result: type[Result]
    doc: str = ""


@dataclass(frozen=True)
class EventSpec:
    name: str
    payload: type[Payload]
    doc: str = ""


CANONICAL_METHODS: dict[str, RpcMethodSpec] = {}
SERVER_REQUESTS: dict[str, ServerRequestSpec] = {}
GATEWAY_EVENTS: dict[str, EventSpec] = {}


def canonical_method(
    name: str,
    *,
    params: type[Params],
    result: type[Result],
    doc: str = "",
) -> RpcMethodSpec:
    if name in CANONICAL_METHODS:
        raise ValueError(f"Duplicate canonical RPC method registration: {name}")
    spec = RpcMethodSpec(name=name, params=params, result=result, doc=doc)
    CANONICAL_METHODS[name] = spec
    return spec


def server_request(
    name: str,
    *,
    params: type[Params],
    result: type[Result],
    doc: str = "",
) -> ServerRequestSpec:
    if name in SERVER_REQUESTS:
        raise ValueError(f"Duplicate server request registration: {name}")
    spec = ServerRequestSpec(name=name, params=params, result=result, doc=doc)
    SERVER_REQUESTS[name] = spec
    return spec


def gateway_event(
    name: str,
    *,
    payload: type[Payload],
    doc: str = "",
) -> EventSpec:
    if name in GATEWAY_EVENTS:
        raise ValueError(f"Duplicate gateway event registration: {name}")
    spec = EventSpec(name=name, payload=payload, doc=doc)
    GATEWAY_EVENTS[name] = spec
    return spec


def _format_validation_error(err: ValidationError) -> tuple[str, str]:
    first = err.errors()[0] if err.errors() else {}
    loc = ".".join(str(part) for part in first.get("loc", ()))
    msg = str(first.get("msg") or str(err))
    return loc, f"{loc}: {msg}" if loc else msg


def validate_model(model_cls: type[BaseModel], raw: object, *, error_code: int) -> BaseModel:
    try:
        return model_cls.model_validate(raw)
    except ValidationError as exc:
        field_path, message = _format_validation_error(exc)
        raise ContractValidationError(error_code, message, field_path=field_path) from exc


def validate_method_params(method: str, raw: object) -> Params:
    spec = CANONICAL_METHODS.get(method)
    if spec is None:
        raise ContractValidationError(-32601, f"Unknown canonical method: {method}")
    return validate_model(spec.params, raw, error_code=4001)  # type: ignore[return-value]


def validate_method_result(method: str, raw: object) -> Result:
    spec = CANONICAL_METHODS.get(method)
    if spec is None:
        raise ContractValidationError(-32601, f"Unknown canonical method: {method}")
    return validate_model(spec.result, raw, error_code=5001)  # type: ignore[return-value]


def validate_event_payload(event_name: str, raw: object) -> Payload:
    spec = GATEWAY_EVENTS.get(event_name)
    if spec is None:
        raise ContractValidationError(5002, f"Unknown gateway event: {event_name}")
    return validate_model(spec.payload, raw, error_code=5003)  # type: ignore[return-value]


__all__ = [
    "CANONICAL_METHODS",
    "EventSpec",
    "GATEWAY_EVENTS",
    "RpcMethodSpec",
    "SERVER_REQUESTS",
    "ServerRequestSpec",
    "canonical_method",
    "gateway_event",
    "server_request",
    "validate_event_payload",
    "validate_method_params",
    "validate_method_result",
]
