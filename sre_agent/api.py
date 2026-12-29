"""HTTP API: raise an alert, answer an approval, read the report.

uvicorn sre_agent.api:app        PLANNER=claude uses Claude instead of the runbook
"""

import os
from typing import Literal

from fastapi import FastAPI, HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from .graph import build_graph, report
from .oncall import ROSTER
from .planner import ClaudePlanner, Planner, RunbookPlanner
from .scenarios import SCENARIOS, start


class Alert(BaseModel):
    scenario: Literal[tuple(SCENARIOS)]


class Decision(BaseModel):
    approve: bool
    engineer: str


class Incident(BaseModel):
    id: int
    status: str
    approval: dict | None = None  # what an engineer is being asked to approve
    tickets: list[dict] = []  # one for each service at fault
    timeline: list[str]
    report: str | None = None


def default_planner() -> Planner:
    if os.environ.get("PLANNER") == "claude":
        import anthropic

        return ClaudePlanner(anthropic.AsyncAnthropic())
    return RunbookPlanner()


def create_app(planner: Planner | None = None) -> FastAPI:
    app = FastAPI(title="AI Site Reliability Engineer")
    planner = planner or default_planner()
    roster = [e.model_copy() for e in ROSTER]
    saver = InMemorySaver()
    runs = {}

    def config(incident: int) -> dict:
        return {"configurable": {"thread_id": str(incident)}}

    def view(incident: int, state: dict) -> Incident:
        waiting = state.get("__interrupt__")
        return Incident(
            id=incident,
            status="waiting_for_approval" if waiting else state["status"],
            approval=waiting[0].value if waiting else None,
            tickets=state.get("tickets", []),
            timeline=state["timeline"],
            report=None if waiting else report(state),
        )

    @app.post("/incidents", status_code=201)
    async def raise_alert(alert: Alert) -> Incident:
        incident = len(runs) + 1
        runs[incident] = build_graph(planner, start(alert.scenario), roster, saver)
        return view(incident, await runs[incident].ainvoke({}, config(incident)))

    @app.post("/incidents/{incident}/decision")
    async def decide(incident: int, decision: Decision) -> Incident:
        if incident not in runs:
            raise HTTPException(404, "No such incident")
        if not (await runs[incident].aget_state(config(incident))).interrupts:
            raise HTTPException(409, "Nothing is waiting for approval")
        answer = Command(resume=decision.model_dump())
        return view(incident, await runs[incident].ainvoke(answer, config(incident)))

    return app


app = create_app()
