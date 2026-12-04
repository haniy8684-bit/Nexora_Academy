"""Offline provider routing. Only the bundled deterministic adapter may run."""

from contextvars import ContextVar
from threading import Lock
from typing import NamedTuple, Protocol

from .policy import require


class AIProvider(Protocol):
    def generate(self, catalog: dict, selections: dict) -> dict: ...


class ControlledMockProvider:
    """Echo excerpt indices without inference, credentials, I/O or model calls."""

    name = "controlled-mock"

    def generate(self, catalog: dict, selections: dict) -> dict:
        require(isinstance(catalog, dict), "Invalid catalog")
        require(isinstance(selections, dict), "Invalid selections")
        return selections


class Selection(NamedTuple):
    indices: dict
    provenance: dict


def mock_label(fallback):
    return {
        "provider": "controlled-mock",
        "kind": "controlled_mock",
        "real_ai": False,
        "fallback": fallback,
    }


class QuotaManager:
    """An atomic, per-router budget for local simulation attempts."""

    def __init__(self, limit=25):
        require(type(limit) is int and 0 <= limit <= 1000, "Invalid AI quota")
        self.limit = limit
        self._used = {}
        self._lock = Lock()

    def reserve(self, provider_name):
        require(isinstance(provider_name, str) and provider_name, "Invalid provider")
        with self._lock:
            used = self._used.get(provider_name, 0)
            require(used < self.limit, "AI provider quota exhausted")
            self._used[provider_name] = used + 1

    def used(self, provider_name):
        with self._lock:
            return self._used.get(provider_name, 0)


class AIProviderRouter:
    _local: list[AIProvider]
    _last: ContextVar[dict | None]

    def __init__(self, providers=(), *, quota_limit=25, real_ai_authorized=False):
        require(
            real_ai_authorized is False,
            "External generation is disabled in this release",
        )
        # A prospective adapter must never be polled to discover its own permissions.
        self._local = [
            provider
            for provider in providers
            if type(provider) is ControlledMockProvider
        ]
        self.quota = QuotaManager(quota_limit)
        self._last = ContextVar("last_mock_output", default=None)

    def status(self) -> dict:
        last = self._last.get()
        return {
            "real_ai_authorized": False,
            "external_expenditure_enabled": False,
            "providers": [dict(mock_label(False), available=True) for _ in self._local],
            "last": None if last is None else dict(last),
        }

    def propose(self, catalog: dict, selections: dict) -> Selection:
        require(
            isinstance(catalog, dict) and isinstance(selections, dict),
            "Invalid local proposal",
        )
        for provider in self._local:
            try:
                self.quota.reserve("controlled-mock")
                indices = provider.generate(catalog, selections)
                require(isinstance(indices, dict), "Invalid provider response")
            except (OSError, RuntimeError, ValueError):
                continue
            fallback = False
            break
        else:
            indices = selections
            fallback = True
        label = mock_label(fallback)
        self._last.set(dict(label))
        return Selection(indices, label)

    def select(self, catalog: dict, selections: dict) -> dict:
        return self.propose(catalog, selections).indices
