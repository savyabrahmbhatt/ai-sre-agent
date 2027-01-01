"""sre-agent run <scenario> | sre-agent evaluate"""

import argparse
import asyncio
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .evaluate import compare, overlap_table, overlaps, table
from .graph import build_graph, report
from .oncall import ROSTER
from .planner import ClaudePlanner, RunbookPlanner
from .recovery import crash_table, crashes
from .runsheet import RunSheet, render
from .scenarios import SCENARIOS, start


async def handle(name: str, planner) -> str:
    """One incident, with you as the engineer who approves risky actions."""
    roster = [e.model_copy() for e in ROSTER]
    graph = build_graph(planner, start(name), roster, InMemorySaver())
    config = {"configurable": {"thread_id": name}}
    state = await graph.ainvoke({}, config)
    while "__interrupt__" in state:
        ask = state["__interrupt__"][0].value
        print(render(RunSheet(**ask["plan"])), f"\n\nNeeds approval: {ask['risk']}")
        approve = input("Approve? [y/N] ").strip().lower() == "y"
        answer = {"approve": approve, "engineer": "You"}
        state = await graph.ainvoke(Command(resume=answer), config)
    return report(state)


def main() -> None:
    parser = argparse.ArgumentParser(prog="sre-agent", description="AI Site Reliability Engineer")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="handle one simulated incident")
    run.add_argument("scenario", choices=SCENARIOS)
    run.add_argument("--claude", action="store_true", help="plan with Claude (needs an API key)")
    evaluate = commands.add_parser("evaluate", help="run every scenario and write RESULTS.md")
    evaluate.add_argument("--seeds", type=int, default=50)
    args = parser.parse_args()

    if args.command == "run":
        planner = RunbookPlanner()
        if args.claude:
            import anthropic

            planner = ClaudePlanner(anthropic.AsyncAnthropic())
        print(asyncio.run(handle(args.scenario, planner)))
    else:
        text = table(asyncio.run(compare(args.seeds)))
        text += "\n" + overlap_table(asyncio.run(overlaps()))
        text += "\n" + crash_table(asyncio.run(crashes()))
        Path("RESULTS.md").write_text(f"# Results\n\nWritten by `sre-agent evaluate`.\n\n{text}")
        print(text)
