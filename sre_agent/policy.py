"""What the agent may do alone. This is code, so a wrong or manipulated plan cannot widen it."""

from typing import Literal

from pydantic import BaseModel

from .planner import suspects
from .world import Action

RECENT = 60  # minutes
BUSY = 0.8  # CPU above which more replicas could help
MAX_ACTIONS = 3  # per incident, then a person takes over


class Ruling(BaseModel):
    verdict: Literal["auto", "ask", "unsupported", "deny"]
    reason: str


def unsupported(action: Action, evidence: dict) -> str | None:
    """Why the evidence already rules a risky action out, if it does.

    Asking anyway would spend an engineer's attention on a question with a known answer.
    """
    if action.kind == "disable_flag":
        target = evidence["flags"][action.target]["service"]
    else:
        target = action.target
    if target not in suspects(evidence):
        return f"errors do not start in {target}"
    service = evidence["services"][target]
    if action.kind == "rollback" and service["minutes_since_deploy"] is None:
        return "there is no deploy to undo"
    if action.kind == "scale" and action.replicas <= service["replicas"]:
        return "it would not add capacity"
    if action.kind == "scale" and service["cpu"] < BUSY:
        return "the service is not short of capacity"
    return None


def rule(
    action: Action,
    evidence: dict,
    tried: list[str],
    rejected: list[str],
    *,
    check_evidence: bool = True,
) -> Ruling:
    """Rule on one action. check_evidence=False asks about every risky action, for comparison."""
    ruling = _risk(action, evidence, tried, rejected)
    if ruling.verdict == "ask" and check_evidence:
        why = unsupported(action, evidence)
        if why:
            return Ruling(verdict="unsupported", reason=why)
    return ruling


def _risk(action: Action, evidence: dict, tried: list[str], rejected: list[str]) -> Ruling:
    def ruling(verdict, reason):
        return Ruling(verdict=verdict, reason=reason)

    if len(tried) >= MAX_ACTIONS:
        return ruling("deny", f"already tried {MAX_ACTIONS} actions")
    if str(action) in tried:
        return ruling("deny", "already tried, and it did not help")

    if str(action) in rejected:
        return ruling("deny", "an engineer already rejected it")

    if action.kind == "disable_flag":
        flag = evidence["flags"].get(action.target)
        if flag is None:
            return ruling("deny", "no such active flag")
        if flag["minutes_since_change"] > RECENT:
            return ruling("ask", "the flag has been on for a while, so others may rely on it")
        return ruling("auto", "undoes a recent flag change")

    service = evidence["services"].get(action.target)
    if service is None:
        return ruling("deny", "no such service")
    if action.kind == "failover" and not service["stateful"]:
        return ruling("deny", "only a database can fail over")
    if service["stateful"]:
        return ruling("ask", "changes a database")

    match action.kind:
        case "rollback":
            age = service["minutes_since_deploy"]
            if age is None or age > RECENT:
                return ruling("ask", "no recent deploy to undo")
            return ruling("auto", "undoes a recent deploy")
        case "scale":
            size, now = action.replicas, service["replicas"]
            if size is None or size > service["max_replicas"]:
                return ruling("deny", "outside the service's size limits")
            if size <= now or size > 2 * now:
                return ruling("ask", "only growth up to double is automatic")
            return ruling("auto", "adds capacity within limits")
        case _:
            return ruling("auto", "rolling restart of a stateless service")
