"""A small simulated production system that breaks in realistic ways.

One tick is one minute. Users only see the gateway, and errors travel up the dependency graph,
so the service that raises the alert is often not the one that is broken.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

Kind = Literal["restart", "rollback", "scale", "disable_flag", "failover"]
MINUTES = {"restart": 2, "rollback": 3, "scale": 2, "disable_flag": 1, "failover": 5}
DATABASE_DOWN = 5  # minutes a database restart or an unneeded failover costs
HEALTHY = 0.01  # error rate


class Action(BaseModel):
    """One change to production. target is a service, or a flag for disable_flag."""

    kind: Kind
    target: str
    replicas: int | None = None

    def __str__(self) -> str:
        size = f" to {self.replicas} replicas" if self.replicas else ""
        return f"{self.kind} {self.target}{size}"


@dataclass
class Service:
    name: str
    team: str
    depends_on: tuple[str, ...] = ()
    stateful: bool = False
    replicas: int = 3
    max_replicas: int = 10
    demand: float = 1.2  # replicas needed to serve the current traffic
    memory: float = 0.4
    leak: float = 0.0  # memory gained per minute
    fault: float = 0.0  # errors from a cause no action here can fix
    bad_version: bool = False  # the running version causes errors
    deployed: int | None = None  # minute of the latest deploy
    down_until: int = -1
    log: str = "ok"


@dataclass
class Flag:
    service: str
    changed: int
    errors: float = 0.0
    on: bool = True


def services() -> dict[str, Service]:
    return {
        s.name: s
        for s in (
            Service("gateway", "platform", ("checkout", "catalog")),
            Service("checkout", "payments", ("billing", "postgres")),
            Service("billing", "payments", ("postgres",)),
            Service("catalog", "storefront", ("postgres",)),
            Service("postgres", "data", stateful=True),
        )
    }


@dataclass
class World:
    services: dict[str, Service] = field(default_factory=services)
    flags: dict[str, Flag] = field(default_factory=dict)
    leaking_client: str | None = None  # holds every database connection until restarted
    primary_lost: bool = False
    now: int = 60
    made_worse: int = 0  # actions that raised the user-facing error rate
    carried_out: int = 0
    applied: dict[str, str] = field(default_factory=dict)  # the action behind each key
    on_change: Callable[[], None] | None = None  # saves the state, if anything does

    def own_errors(self, s: Service) -> float:
        cpu = s.demand / s.replicas
        causes = [
            s.fault,
            0.4 if s.bad_version else 0,
            0.3 if s.memory > 0.9 else 0,
            1 - 1 / cpu if cpu > 1 else 0,
            1.0 if self.now < s.down_until else 0,
            *(f.errors for f in self.flags.values() if f.on and f.service == s.name),
        ]
        if s.name == "postgres":
            causes += [0.5 if self.leaking_client else 0, 1.0 if self.primary_lost else 0]
        return max(causes)

    def errors(self, name: str) -> float:
        s = self.services[name]
        return max(self.own_errors(s), *(0.9 * self.errors(d) for d in s.depends_on), 0)

    def tick(self, minutes: int) -> None:
        for _ in range(minutes):
            self.now += 1
            for s in self.services.values():
                s.memory = min(1.0, s.memory + s.leak)

    def wait(self, minutes: int) -> None:
        self.tick(minutes)
        self._changed()

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    def apply(self, action: Action, key: str) -> None:
        """Carry out an action once. Repeating a key, as after a crash, changes nothing."""
        if key in self.applied:
            if self.applied[key] != str(action):
                raise ValueError(f"{key} was already used for: {self.applied[key]}")
            return
        self.applied[key] = str(action)
        self.carried_out += 1
        before = self.errors("gateway")
        s = self.services.get(action.target)
        match action.kind:
            case "disable_flag":
                self.flags[action.target].on = False
            case "scale":
                s.replicas = max(1, min(action.replicas or s.replicas, s.max_replicas))
            case "restart":
                s.memory = 0.4
                if self.leaking_client == s.name:
                    self.leaking_client = None
                if s.stateful:
                    s.down_until = self.now + DATABASE_DOWN
            case "rollback":
                if s.deployed is None:
                    s.bad_version = True  # the older version no longer fits the database schema
                else:
                    s.bad_version, s.deployed = False, None
                    s.log = "ok"
            case "failover":
                if not self.primary_lost:
                    s.down_until = self.now + DATABASE_DOWN
                self.primary_lost = False
        self.made_worse += self.errors("gateway") > before + 0.05
        self.tick(MINUTES[action.kind])
        self._changed()

    def last_log(self, s: Service) -> str:
        """Only the latest line is visible, so one database fault can hide another."""
        if s.name == "postgres" and self.primary_lost:
            return "primary unreachable; replica is up to date"
        if s.name == "postgres" and self.leaking_client:
            return f"too many connections: 480 of 500 held by {self.leaking_client}"
        return s.log

    def evidence(self) -> dict:
        """What monitoring shows. It never says what the fault is."""
        return {
            "minute": self.now,
            "services": {
                s.name: {
                    "error_rate": round(self.errors(s.name), 3),
                    "cpu": round(min(1.0, s.demand / s.replicas), 2),
                    "memory": round(s.memory, 2),
                    "replicas": s.replicas,
                    "max_replicas": s.max_replicas,
                    "depends_on": list(s.depends_on),
                    "stateful": s.stateful,
                    "minutes_since_deploy": None if s.deployed is None else self.now - s.deployed,
                    "last_log": self.last_log(s),
                }
                for s in self.services.values()
            },
            "flags": {
                name: {"service": f.service, "minutes_since_change": self.now - f.changed}
                for name, f in self.flags.items()
                if f.on
            },
        }
