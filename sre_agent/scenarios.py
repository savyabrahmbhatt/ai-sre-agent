"""Thirteen incidents. Each sets up a fault and records what a good response would be.

Two can also overlap, as when a deploy goes wrong during a database failure.
"""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations

from .world import Action, Flag, World


@dataclass(frozen=True)
class Scenario:
    name: str
    break_it: Callable[[World], None]
    team: str | None  # owns the root cause; None when nothing is wrong
    fixes: tuple[str, ...] = ()  # actions that restore service; empty when a person must


def bad_deploy(w: World) -> None:
    s = w.services["checkout"]
    s.bad_version, s.deployed, s.log = True, w.now - 8, "TypeError: cart.total is undefined"


def bad_flag(w: World) -> None:
    w.flags["new-ranking"] = Flag("catalog", w.now - 6, errors=0.35)
    w.services["catalog"].log = "ranking: deadline exceeded"


def memory_leak(w: World) -> None:
    s = w.services["billing"]
    s.memory, s.leak, s.log = 0.97, 0.005, "container killed: out of memory"


def traffic_spike(w: World) -> None:
    w.services["catalog"].demand = 4.5
    w.services["catalog"].log = "request queue full"


def spike_after_deploy(w: World) -> None:
    traffic_spike(w)
    w.services["catalog"].deployed = w.now - 20  # unrelated, but looks guilty


def flag_and_deploy(w: World) -> None:
    bad_flag(w)
    w.services["catalog"].deployed = w.now - 15  # unrelated


def db_connections(w: World) -> None:
    w.leaking_client = "checkout"


def db_primary_lost(w: World) -> None:
    w.primary_lost = True


def db_bad_config(w: World) -> None:
    s = w.services["postgres"]
    s.bad_version, s.deployed, s.log = True, w.now - 5, "out of shared memory after config change"


def provider_down(w: World) -> None:
    w.services["billing"].fault = 0.6
    w.services["billing"].log = "card provider: 503 Service Unavailable"


def expired_certificate(w: World) -> None:
    w.services["gateway"].fault = 1.0
    w.services["gateway"].log = "x509: certificate has expired"


def spike_beyond_capacity(w: World) -> None:
    w.services["gateway"].demand = 14
    w.services["gateway"].log = "request queue full"


SCENARIOS = {
    s.name: s
    for s in (
        Scenario("bad-deploy", bad_deploy, "payments", ("rollback checkout",)),
        Scenario("bad-flag", bad_flag, "storefront", ("disable_flag new-ranking",)),
        Scenario("memory-leak", memory_leak, "payments", ("restart billing",)),
        Scenario("traffic-spike", traffic_spike, "storefront", ("scale catalog",)),
        Scenario("spike-after-deploy", spike_after_deploy, "storefront", ("scale catalog",)),
        Scenario("flag-and-deploy", flag_and_deploy, "storefront", ("disable_flag new-ranking",)),
        Scenario("db-connections", db_connections, "payments", ("restart checkout",)),
        Scenario("db-primary-lost", db_primary_lost, "data", ("failover postgres",)),
        Scenario("db-bad-config", db_bad_config, "data", ("rollback postgres",)),
        Scenario("provider-down", provider_down, "payments"),
        Scenario("expired-certificate", expired_certificate, "platform"),
        Scenario("spike-beyond-capacity", spike_beyond_capacity, "platform"),
        Scenario("false-alarm", lambda w: None, None),
    )
}


# Every two different faults. Pairs with the same fix are one fault set up twice.
PAIRS = [
    (a.name, b.name)
    for a, b in combinations(SCENARIOS.values(), 2)
    if a.team and b.team and not (a.fixes and a.fixes == b.fixes)
]


def start(*names: str) -> World:
    world = World()
    for name in names:
        SCENARIOS[name].break_it(world)
    return world


def engineer_would_approve(names: tuple[str, ...], action: Action) -> bool:
    """Stands in for a competent engineer in the evaluation."""
    if action.kind == "scale" and (action.replicas or 0) < 5:
        return False  # too small for any of the traffic spikes
    return any(f"{action.kind} {action.target}" in SCENARIOS[n].fixes for n in names)
