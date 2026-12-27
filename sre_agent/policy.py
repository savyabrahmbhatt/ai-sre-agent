"""What the agent may do alone. This is code, so a wrong or manipulated plan cannot widen it."""

from typing import Literal

from pydantic import BaseModel

from .world import Action

RECENT = 60  # minutes
MAX_ACTIONS = 3  # per incident, then a person takes over


class Ruling(BaseModel):
    verdict: Literal["auto", "ask", "deny"]
    reason: str


def rule(action: Action, evidence: dict, tried: list[str], rejected: list[str]) -> Ruling:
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
