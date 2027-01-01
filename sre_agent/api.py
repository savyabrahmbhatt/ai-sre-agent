"""HTTP API: raise an alert, answer an approval, read the report.

Incidents are kept on disk in SRE_DATA, and unfinished ones resume when the API starts.

uvicorn sre_agent.api:app        PLANNER=claude uses Claude instead of the runbook
"""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel

from .graph import build_graph, report
from .oncall import ROSTER
from .planner import ClaudePlanner, Planner, RunbookPlanner
from .production import Production
from .recovery import advance
from .scenarios import SCENARIOS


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


def create_app(planner: Planner | None = None, data: Path | None = None) -> FastAPI:
    planner = planner or default_planner()
    data = data or Path(os.environ.get("SRE_DATA", ".sre-agent"))
    roster = [e.model_copy() for e in ROSTER]
    runs = {}

    def config(incident: int) -> dict:
        return {"configurable": {"thread_id": str(incident)}}

    def view(incident: int, saved) -> Incident:
        state, waiting = saved.values, saved.interrupts
        status = "waiting_for_approval" if waiting else state.get("status", "in_progress")
        return Incident(
            id=incident,
            status=status,
            approval=waiting[0].value if waiting else None,
            tickets=state.get("tickets", []),
            timeline=state.get("timeline", []),
            report=report(state) if "status" in state else None,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        data.mkdir(parents=True, exist_ok=True)
        app.state.production = production = Production(data / "production.db")
        async with AsyncSqliteSaver.from_conn_string(str(data / "agent.db")) as saver:
            app.state.saver = saver
            unfinished = []
            for incident in production.ids():
                runs[incident] = build_graph(planner, production.load(incident), roster, saver)
                saved = await runs[incident].aget_state(config(incident))
                if "status" not in saved.values:
                    unfinished.append(incident)
                for ticket in saved.values.get("tickets", []):
                    for engineer in roster:
                        engineer.open_incidents += engineer.name == ticket["engineer"]
            for incident in unfinished:  # after every existing ticket has been counted
                await advance(runs[incident], config(incident))
            yield
        production.close()

    app = FastAPI(title="AI Site Reliability Engineer", lifespan=lifespan)

    def find(incident: int):
        if incident not in runs:
            raise HTTPException(404, "No such incident")
        return runs[incident]

    @app.post("/incidents", status_code=201)
    async def raise_alert(alert: Alert) -> Incident:
        production = app.state.production
        incident = production.open(alert.scenario)
        world = production.load(incident)
        runs[incident] = build_graph(planner, world, roster, app.state.saver)
        return view(incident, await advance(runs[incident], config(incident)))

    @app.get("/incidents/{incident}")
    async def read(incident: int) -> Incident:
        return view(incident, await find(incident).aget_state(config(incident)))

    @app.post("/incidents/{incident}/decision")
    async def decide(incident: int, decision: Decision) -> Incident:
        graph = find(incident)
        if not (await graph.aget_state(config(incident))).interrupts:
            raise HTTPException(409, "Nothing is waiting for approval")
        return view(incident, await advance(graph, config(incident), decision.model_dump()))

    return app


app = create_app()
