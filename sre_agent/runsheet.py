"""The detailed plan for one action, written before it runs.

It is computed from the evidence, not by the model, so an engineer who is asked to approve an
action can rely on what it says about impact and undoing it.
"""

from pydantic import BaseModel

from .world import DATABASE_DOWN, HEALTHY, MINUTES, Action

SETTLE = 2  # minutes to wait before judging an action


class RunSheet(BaseModel):
    action: str
    because: str
    affects: list[str]  # the service that changes, then everything that depends on it
    minutes: int
    interruption: str
    success: str
    if_it_fails: str
    undo: str
    result: str | None = None  # filled in once the action has been checked


def dependents(name: str, services: dict) -> list[str]:
    """Every service that reaches this one, directly or through others."""
    found = [name]
    for current in found:  # grows while it is walked
        found += [s for s in services if current in services[s]["depends_on"] and s not in found]
    return found[1:]


def write(action: Action, cause: str, evidence: dict, attempts_left: int) -> RunSheet:
    """Plan an action the policy accepts, so its target exists in the evidence."""
    services, target = evidence["services"], action.target
    changed = evidence["flags"][target]["service"] if action.kind == "disable_flag" else target
    service = services[changed]
    if service["stateful"] and action.kind in ("restart", "failover"):
        interruption = f"{changed} can be unavailable for up to {DATABASE_DOWN} minutes"
    else:
        interruption = "none expected"
    undo = {
        "restart": "not needed, the version and settings stay the same",
        "rollback": f"deploy the current version of {changed} again",
        "scale": f"scale {changed} back to {service['replicas']} replicas",
        "disable_flag": f"turn {target} on again",
        "failover": "fail back once the old primary is healthy and in sync",
    }[action.kind]
    return RunSheet(
        action=str(action),
        because=cause,
        affects=[changed, *dependents(changed, services)],
        minutes=MINUTES[action.kind],
        interruption=interruption,
        success=f"at most {HEALTHY:.0%} of user requests failing, {SETTLE} minutes after it ends",
        if_it_fails=(
            f"plan again, with {attempts_left} more to try"
            if attempts_left
            else "hand over to an engineer"
        ),
        undo=undo,
    )


def render(sheet: RunSheet) -> str:
    lines = [
        f"### {sheet.action}",
        "",
        f"- **Why:** {sheet.because}",
        f"- **Affects:** {', '.join(sheet.affects)}",
        f"- **Takes:** {sheet.minutes} min. Interruption: {sheet.interruption}",
        f"- **Success means:** {sheet.success}",
        f"- **If it fails:** {sheet.if_it_fails}",
        f"- **Undo:** {sheet.undo}",
    ]
    if sheet.result:
        lines.append(f"- **Result:** {sheet.result}")
    return "\n".join(lines)
