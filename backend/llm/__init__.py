"""The model provider the assistant runs on.

`provider()` returns the adapter named by `LLM_PROVIDER` (scripts/config.py). Adapters are
imported when first asked for, so a deployment loads only the SDK it runs on. The interface and
its types are in backend/llm/port.py.
"""

from __future__ import annotations

import importlib

from backend.llm.port import Completion, Provider, ProviderError, Reply, Usage
from scripts import config

# Provider name -> (module, class) of its adapter.
ADAPTERS: dict[str, tuple[str, str]] = {
    "anthropic": ("backend.llm.anthropic_api", "AnthropicProvider"),
}

__all__ = ["ADAPTERS", "Completion", "Provider", "ProviderError", "Reply", "Usage", "provider"]


def provider(name: str | None = None) -> Provider:
    """A new provider: the adapter of `name`, or of the configured `LLM_PROVIDER`.

    Raises `ValueError` for a name that has no adapter."""
    name = config.llm_provider_name() if name is None else name
    entry = ADAPTERS.get(name)
    if entry is None:
        raise ValueError(f"unknown model provider: {name!r}")
    module, cls = entry
    return getattr(importlib.import_module(module), cls)()
