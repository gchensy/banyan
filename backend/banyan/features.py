"""Capability switches in one place (docs/02 §3).

Business code asks ``enabled("signup", settings)`` instead of scattering ``if settings.x`` checks,
so turning a capability on or off is one entry here. The human-in-the-loop publish gate is
deliberately NOT a feature: nothing configurable can switch it off.
"""

from collections.abc import Callable
from dataclasses import dataclass

from .config import Settings


@dataclass(frozen=True)
class Feature:
    name: str
    description: str
    is_on: Callable[[Settings], bool]


FEATURES: dict[str, Feature] = {
    f.name: f
    for f in (
        Feature(
            "signup",
            "People can register themselves (approval or open mode)",
            lambda s: s.signup_mode != "closed",
        ),
        Feature("mcp_http", "The Streamable HTTP MCP endpoint at /mcp", lambda s: s.mcp_http_enabled),
        Feature("worker", "The job worker runs inside the API process", lambda s: s.run_worker),
    )
}


def enabled(name: str, settings: Settings) -> bool:
    feature = FEATURES.get(name)
    if feature is None:
        raise KeyError(f"unknown feature {name!r}")
    return feature.is_on(settings)
