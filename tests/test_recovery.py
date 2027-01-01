"""Stop the agent at the worst moments, start it again and check what production went through."""

import asyncio
import os
import signal
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from sre_agent.api import create_app
from sre_agent.planner import RunbookPlanner
from sre_agent.production import Production
from sre_agent.recovery import CRASH_POINTS, crash_and_resume, crashes
from sre_agent.world import Action, World

YES = {"approve": True, "engineer": "Farid"}


def killed_at(point, folder):
    """In its own process: approve a failover, then die by SIGKILL around the action."""
    from sre_agent import production, recovery

    recovery.Crash = lambda point: os.kill(os.getpid(), signal.SIGKILL)
    load = production.Production.load

    def load_crashing(self, incident):
        world = load(self, incident)
        recovery.crash_during_action(world, point)
        return world

    production.Production.load = load_crashing
    with TestClient(create_app(RunbookPlanner(), folder)) as client:
        client.post("/incidents", json={"scenario": "db-primary-lost"})
        client.post("/incidents/1/decision", json=YES)


@pytest.mark.parametrize("point", CRASH_POINTS)
def test_a_killed_process_finishes_the_incident_when_it_starts_again(point, tmp_path):
    code = (
        "import sys; from pathlib import Path; from test_recovery import killed_at; "
        "killed_at(sys.argv[1], Path(sys.argv[2]))"
    )
    command = [sys.executable, "-c", code, point, str(tmp_path)]
    died = subprocess.run(command, cwd=os.path.dirname(__file__), timeout=60)
    assert died.returncode == -signal.SIGKILL

    production = Production(tmp_path / "production.db")
    assert production.load(1).carried_out == (1 if point == "after" else 0)

    with TestClient(create_app(RunbookPlanner(), tmp_path)) as client:
        incident = client.get("/incidents/1").json()
    assert incident["status"] == "restored"
    assert incident["tickets"][0]["engineer"] == "Farid"
    world = production.load(1)
    assert list(world.applied.values()) == ["failover postgres"]
    assert (world.carried_out, world.made_worse) == (1, 0)


def test_an_approval_can_be_answered_after_a_restart(tmp_path):
    with TestClient(create_app(RunbookPlanner(), tmp_path)) as client:
        client.post("/incidents", json={"scenario": "db-primary-lost"})
    with TestClient(create_app(RunbookPlanner(), tmp_path)) as client:
        assert client.get("/incidents/1").json()["status"] == "waiting_for_approval"
        assert client.post("/incidents/1/decision", json=YES).json()["status"] == "restored"
        assert client.get("/incidents/2").status_code == 404


def test_workload_is_counted_again_after_a_restart(tmp_path):
    engineers = []
    for _ in range(2):
        with TestClient(create_app(RunbookPlanner(), tmp_path)) as client:
            done = client.post("/incidents", json={"scenario": "bad-deploy"}).json()
            engineers.append(done["tickets"][0]["engineer"])
    assert engineers == ["Chen", "Divya"]


def test_no_action_runs_twice_at_any_crash_point():
    counts = asyncio.run(crashes())
    assert (counts["runs"], counts["restored"], counts["twice"]) == (27, 27, 0)
    assert counts["twice_without_keys"] == 9  # the crash test can see a repeated action


def test_without_keys_a_repeated_failover_takes_the_database_down(tmp_path):
    _, world = asyncio.run(crash_and_resume("db-primary-lost", "after", tmp_path, keys=False))
    assert (world.carried_out, world.made_worse) == (2, 1)


def test_a_key_cannot_be_reused_for_another_action():
    world = World()
    world.apply(Action(kind="restart", target="billing"), key="attempt-0")
    with pytest.raises(ValueError, match="already used"):
        world.apply(Action(kind="restart", target="checkout"), key="attempt-0")
