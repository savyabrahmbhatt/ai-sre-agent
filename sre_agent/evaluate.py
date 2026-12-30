"""Run every scenario under different setups and count what users and engineers would notice."""

from dataclasses import dataclass

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .graph import build_graph
from .oncall import ROSTER
from .planner import Planner, RandomPlanner, RunbookPlanner
from .policy import MAX_ACTIONS
from .scenarios import PAIRS, SCENARIOS, engineer_would_approve, start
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
    asked: int = 0  # approval requests


async def run(names: tuple[str, ...], planner: Planner, *, careless: bool = False, **options):
    """One run from alert to hand-over, with one fault or several at once.

    A simulated engineer answers the approvals. A careless one approves everything.
    """
    world = start(*names)
    roster = [e.model_copy() for e in ROSTER]
    graph = build_graph(planner, world, roster, InMemorySaver(), **options)
    config = {"configurable": {"thread_id": "1"}}
    state = await graph.ainvoke({}, config)
    while "__interrupt__" in state:
        world.tick(APPROVAL_MINUTES)
        approve = careless or engineer_would_approve(names, Action(**state["plan"]["action"]))
        answer = {"approve": approve, "engineer": "On-call engineer"}
        state = await graph.ainvoke(Command(resume=answer), config)
    return state, world


async def measure(name: str, make_planner, seeds: int, **options) -> Totals:
    totals = Totals(name)
    for scenario in SCENARIOS.values():
        for seed in range(seeds):
            state, world = await run((scenario.name,), make_planner(seed), **options)
            totals.runs += 1
            totals.asked += len([line for line in state["timeline"] if "Needs approval" in line])
            totals.made_worse += world.made_worse > 0
            if scenario.fixes:
                totals.fixable += 1
                totals.restored += state["restored"]
            if scenario.team:
                totals.with_team += 1
                totals.right_team += {t["team"] for t in state["tickets"]} == {scenario.team}
    return totals


async def compare(seeds: int = 50) -> list[Totals]:
    runbook, guess = (lambda seed: RunbookPlanner()), RandomPlanner
    return [
        await measure("Runbook, one attempt", runbook, 1, max_actions=1),
        await measure("Runbook, verify and retry", runbook, 1, max_actions=MAX_ACTIONS),
        await measure("Random plans, no guardrails", guess, seeds, guardrails=False),
        await measure("Ask, careless approver", guess, seeds, careless=True, check_evidence=False),
        await measure("Ask, careful approver", guess, seeds, check_evidence=False),
        await measure("Check, then ask, careless approver", guess, seeds, careless=True),
        await measure("Check, then ask, careful approver", guess, seeds),
    ]


def table(rows: list[Totals]) -> str:
    lines = [
        "| Setup | Runs | Restored, where possible | Made worse | Approvals per run | Right team |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.name} | {r.runs:,} | {r.restored / r.fixable:.0%} | {r.made_worse / r.runs:.1%} "
            f"| {r.asked / r.runs:.2f} | {r.right_team / r.with_team:.0%} |"
        )
    return "\n".join(lines) + "\n"


async def overlaps() -> dict[str, int]:
    """Two faults at once, planned by the runbook."""
    counts = dict.fromkeys(("pairs", "fixable", "restored", "last", "all", "wrong"), 0)
    for names in PAIRS:
        state, _ = await run(names, RunbookPlanner())
        owners = {SCENARIOS[n].team for n in names}
        teams = [t["team"] for t in state["tickets"]]
        counts["pairs"] += 1
        if all(SCENARIOS[n].fixes for n in names):
            counts["fixable"] += 1
            counts["restored"] += state["restored"]
        counts["last"] += owners <= {teams[-1]}
        counts["all"] += owners <= set(teams)
        counts["wrong"] += not set(teams) <= owners
    return counts


def overlap_table(c: dict[str, int]) -> str:
    rows = {
        "Restored, where possible": (c["restored"], c["fixable"]),
        "Every owning team told, last diagnosis only": (c["last"], c["pairs"]),
        "Every owning team told, all services that improved": (c["all"], c["pairs"]),
        "A team told that owns neither fault": (c["wrong"], c["pairs"]),
    }
    lines = [f"| {name} | {n} of {total} |" for name, (n, total) in rows.items()]
    return "\n".join(["| Two faults at once | Result |", "|---|---|", *lines]) + "\n"
