# credit budget with hard caps and in-flight reservations (so parallel workers can't overshoot)
from __future__ import annotations

import threading
from typing import Dict

from .store import Store


class BudgetExceeded(RuntimeError):
    def __init__(self, provider: str, detail: str):
        super().__init__(f"budget exhausted for '{provider}': {detail}")
        self.provider = provider


class Budget:
    def __init__(self, store: Store, total: float = 0.0, per_provider: Dict[str, float] | None = None):
        self.store = store
        self.total = float(total)
        self.per_provider = dict(per_provider or {})
        self._reserved: Dict[str, float] = {}
        self._lock = threading.Lock()

    def reserve(self, provider: str, credits: float) -> None:
        if credits <= 0:
            return
        with self._lock:
            held = sum(self._reserved.values())
            p_held = self._reserved.get(provider, 0.0)
            cap_p = self.per_provider.get(provider)
            if cap_p is not None and self.store.spent(provider) + p_held + credits > cap_p + 1e-9:
                raise BudgetExceeded(provider, f"provider cap {cap_p:g} reached")
            if self.total and self.store.spent() + held + credits > self.total + 1e-9:
                raise BudgetExceeded(provider, f"total cap {self.total:g} reached")
            self._reserved[provider] = p_held + credits

    def commit(self, provider: str, credits: float, kind: str, gtin: str = "") -> None:
        if credits <= 0:
            return
        with self._lock:
            self._reserved[provider] = max(0.0, self._reserved.get(provider, 0.0) - credits)
            self.store.spend(provider, kind, credits, gtin)

    def release(self, provider: str, credits: float) -> None:
        if credits <= 0:
            return
        with self._lock:
            self._reserved[provider] = max(0.0, self._reserved.get(provider, 0.0) - credits)

    def remaining(self) -> float:
        if not self.total:
            return float("inf")
        return max(0.0, self.total - self.store.spent())
