# provider registry. Resolve by short name, ``package.module:Class`` path or entry point
from __future__ import annotations

import importlib
from typing import Dict, Type

from .base import Provider, ProviderError, build_query
from .localfeed import LocalFeedProvider
from .openfoodfacts import OpenFoodFactsProvider
from .searxng import SearxngProvider
from .serper import SerperProvider

REGISTRY: Dict[str, Type[Provider]] = {
    "serper": SerperProvider,
    "openfoodfacts": OpenFoodFactsProvider,
    "searxng": SearxngProvider,
    "localfeed": LocalFeedProvider,
}


def resolve(name: str) -> Type[Provider]:
    if name in REGISTRY:
        return REGISTRY[name]
    if name == "simulated":
        from ..sim import SimulatedProvider
        return SimulatedProvider
    if ":" in name:                                   # "my_pkg.my_module:MyProvider"
        mod, _, cls = name.partition(":")
        return getattr(importlib.import_module(mod), cls)
    try:                                              # third-party plugins via entry points
        from importlib.metadata import entry_points
        eps = entry_points()
        group = eps.select(group="gtinforge.providers") if hasattr(eps, "select") else eps.get("gtinforge.providers", [])
        for ep in group:
            if ep.name == name:
                return ep.load()
    except Exception:
        pass
    raise ProviderError(f"unknown provider '{name}'. Built-in: {sorted(REGISTRY) + ['simulated']}")
