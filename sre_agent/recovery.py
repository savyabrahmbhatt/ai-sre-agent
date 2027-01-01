"""Pick an incident up where a stopped process left it, and measure that this is safe."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from .graph import build_graph
from .oncall import ROSTER
from .planner import RunbookPlanner
from .production import Production
from .scenarios import SCENARIOS

CRASH_POINTS = ("before", "during", "after")


async def advance(graph, config: dict, answer: dict | None = None):
    """Run until the incident ends or needs an engineer, from wherever it stopped.

    Checkpoints are written before the next step starts ("sync"). The plan is therefore on disk
    before its action runs, and a restart repeats that action instead of choosing another one.
    """
    saved = await graph.aget_state(config)
    if answer is not None:
        await graph.ainvoke(Command(resume=answer), config, durability="sync")
    elif saved.created_at is None:  # stopped before the first checkpoint
        await graph.ainvoke({}, config, durability="sync")
    elif saved.next and not saved.interrupts:
        await graph.ainvoke(None, config, durability="sync")
    else:
        return saved
    return await graph.aget_state(config)


class Crash(Exception):
    pass


def crash_during_action(world, point: str) -> None:
    """Stop at the next action: before it, during it, or after it but before the checkpoint."""
    apply, save = world.apply, world.on_change

    def stop() -> None:
        raise Crash(point)

    def crashing_apply(action, key):
        if point == "before":
            stop()
        world.on_change = stop if point == "during" else save
        apply(action, key)
        stop()

    world.apply = crashing_apply


def forget_keys(world) -> None:
    """The naive version, for comparison: every attempt looks new."""
    apply = world.apply
    world.apply = lambda action, key: apply(action, str(uuid4()))


async def crash_and_resume(name: str, point: str, folder: Path, *, keys: bool = True):
    """Crash at the first action, reopen everything from disk and finish the incident."""
    incident = None
    for crash in (True, False):
        production = Production(folder / "production.db")
        incident = incident or production.open(name)
        world = production.load(incident)
        if not keys:
            forget_keys(world)
        if crash:
            crash_during_action(world, point)
        async with AsyncSqliteSaver.from_conn_string(str(folder / "agent.db")) as saver:
            roster = [e.model_copy() for e in ROSTER]
            graph = build_graph(RunbookPlanner(), world, roster, saver)
            config = {"configurable": {"thread_id": str(incident)}}
            try:
                state = await advance(graph, config)
                while state.interrupts:
                    state = await advance(graph, config, {"approve": True, "engineer": "On-call"})
            except Crash:
                pass
        production.close()
    return state.values, world


async def crashes() -> dict[str, int]:
    """Crash at every point in every incident that an action can fix."""
    counts = dict.fromkeys(("runs", "restored", "twice", "twice_without_keys"), 0)
    for scenario in SCENARIOS.values():
        for point in CRASH_POINTS if scenario.fixes else ():
            for keys in (True, False):
                with TemporaryDirectory() as folder:
                    state, world = await crash_and_resume(
                        scenario.name, point, Path(folder), keys=keys
                    )
                twice = world.carried_out > len(state["tried"])
                if keys:
                    counts["runs"] += 1
                    counts["restored"] += state["restored"]
                    counts["twice"] += twice
                else:
                    counts["twice_without_keys"] += twice
    return counts


def crash_table(c: dict[str, int]) -> str:
    rows = {
        "Restored after the restart": c["restored"],
        "An action ran twice": c["twice"],
        "An action ran twice, without idempotency keys": c["twice_without_keys"],
    }
    lines = [f"| {name} | {n} of {c['runs']} |" for name, n in rows.items()]
    return "\n".join(["| Agent stopped at an action | Result |", "|---|---|", *lines]) + "\n"
