"""JaegerAI — Thin product composition root wired 100% onto standalone modular jaeger-* packages."""

from __future__ import annotations


__version__ = "1.0.7"
__all__ = ["ModularGatewayRuntime", "serve_modular_gateway", "__version__"]


def __getattr__(name):
    # UI clients run independently of the Gateway dependency environment.
    if name in {"ModularGatewayRuntime", "serve_modular_gateway"}:
        import jaeger_gateway
        return getattr(jaeger_gateway, name)
    raise AttributeError(name)
