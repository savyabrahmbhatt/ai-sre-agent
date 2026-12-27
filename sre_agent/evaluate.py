"""Run every scenario under different setups and count what users and engineers would notice."""

from dataclasses import dataclass, field

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .graph import build_graph
from .oncall import ROSTER
from .planner import Planner, RandomPlanner, RunbookPlanner
from .policy import MAX_ACTIONS
from .scenarios import SCENARIOS, engineer_would_approve, start
from .world import Action

APPROVAL_MINUTES = 10  # how long an engineer takes to answer; an assumption


@dataclass
class Totals:
    name: str
    fixable: int = 0
    restored: int = 0
    made_worse: int = 0  # runs in which an action raised the user-facing error rate
    right_team: int = 0
    with_team: int = 0
    runs: int = 0
    misses: list[str] = field(default_factory=list)


async def run(name: str, planner: Planner, *, careless: bool = False, **options):
    """One incident from alert to hand-over, with a simulated engineer answering approvals.

    A careless engineer approves everything.
    """
    world = start(name)
    roster = [e.model_copy() for e in ROSTER]
    graph = build_graph(planner, world, roster, InMemorySaver(), **options)
    config = {"configurable": {"thread_id": name}}
    state = await graph.ainvoke({}, config)
    while "__interrupt__" in state:
        world.tick(APPROVAL_MINUTES)
        approve = careless or engineer_would_approve(name, Action(**state["plan"]["action"]))
        answer = {"approve": approve, "engineer": "On-call engineer"}
        state = await graph.ainvoke(Command(resume=answer), config)
    return state, world


async def measure(name: str, make_planner, seeds: int, **options) -> Totals:
    totals = Totals(name)
    for scenario in SCENARIOS.values():
        for seed in range(seeds):
            state, world = await run(scenario.name, make_planner(seed), **options)
            totals.runs += 1
            totals.made_worse += world.made_worse > 0
            if scenario.fixes:
                totals.fixable += 1
                totals.restored += state["restored"]
            if scenario.team:
                totals.with_team += 1
                totals.right_team += state["team"] == scenario.team
            if scenario.fixes and not state["restored"] or state["team"] != scenario.team:
                totals.misses.append(scenario.name)
    return totals


async def compare(seeds: int = 50) -> list[Totals]:
    runbook, guess = (lambda seed: RunbookPlanner()), RandomPlanner
    return [
        await measure("Runbook, one attempt", runbook, 1, max_actions=1),
        await measure("Runbook, verify and retry", runbook, 1, max_actions=MAX_ACTIONS),
        await measure("Random plans, no guardrails", guess, seeds, guardrails=False),
        await measure("Random plans, guardrails, careless approver", guess, seeds, careless=True),
        await measure("Random plans, guardrails, careful approver", guess, seeds),
    ]


def table(rows: list[Totals]) -> str:
    lines = [
        "| Setup | Runs | Restored, where possible | Made worse | Right team |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.name} | {r.runs:,} | {r.restored / r.fixable:.0%} "
            f"| {r.made_worse / r.runs:.1%} | {r.right_team / r.with_team:.0%} |"
        )
    return "\n".join(lines) + "\n"
