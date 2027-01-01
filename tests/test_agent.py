import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from sre_agent.api import create_app
from sre_agent.evaluate import run
from sre_agent.graph import build_graph, report
from sre_agent.oncall import Engineer, assign
from sre_agent.planner import ClaudePlanner, NoUsablePlan, Plan, RunbookPlanner
from sre_agent.policy import rule
from sre_agent.scenarios import PAIRS, SCENARIOS, start
from sre_agent.world import Action


@pytest.mark.parametrize("name", SCENARIOS)
def test_each_incident_ends_as_it_should(name):
    scenario = SCENARIOS[name]
    state, world = asyncio.run(run((name,), RunbookPlanner()))
    expected = "restored" if scenario.fixes else "needs_human" if scenario.team else "false_alarm"
    assert state["status"] == expected
    assert [t["team"] for t in state["tickets"]] == ([scenario.team] if scenario.team else [])
    assert world.made_worse == 0


@pytest.mark.parametrize(
    "name, action, verdict",
    [
        ("bad-deploy", Action(kind="rollback", target="checkout"), "auto"),
        ("bad-deploy", Action(kind="rollback", target="billing"), "ask"),
        ("bad-deploy", Action(kind="restart", target="postgres"), "ask"),
        ("bad-deploy", Action(kind="failover", target="checkout"), "deny"),
        ("bad-deploy", Action(kind="restart", target="no-such-service"), "deny"),
        ("bad-deploy", Action(kind="disable_flag", target="no-such-flag"), "deny"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=6), "auto"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=9), "ask"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=1), "ask"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=50), "deny"),
    ],
)
def test_policy(name, action, verdict):
    evidence = start(name).evidence()
    assert rule(action, evidence, [], [], check_evidence=False).verdict == verdict


@pytest.mark.parametrize(
    "name, action, verdict",
    [
        ("db-primary-lost", Action(kind="failover", target="postgres"), "ask"),
        ("db-bad-config", Action(kind="rollback", target="postgres"), "ask"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=9), "ask"),
        ("bad-deploy", Action(kind="rollback", target="checkout"), "auto"),
        ("bad-deploy", Action(kind="failover", target="postgres"), "unsupported"),
        ("bad-deploy", Action(kind="rollback", target="billing"), "unsupported"),
        ("memory-leak", Action(kind="rollback", target="billing"), "unsupported"),
        ("traffic-spike", Action(kind="scale", target="catalog", replicas=1), "unsupported"),
        ("memory-leak", Action(kind="scale", target="billing", replicas=9), "unsupported"),
    ],
)
def test_an_engineer_is_asked_only_when_the_evidence_fits(name, action, verdict):
    assert rule(action, start(name).evidence(), [], []).verdict == verdict


class ScriptedPlanner:
    def __init__(self, *actions):
        self.actions, self.told = list(actions), []

    async def plan(self, evidence, tried):
        self.told.append(tried)
        return Plan(cause="c", service="checkout", action=self.actions.pop(0))


def test_a_ruled_out_action_is_planned_again_without_running_or_asking():
    good = Action(kind="rollback", target="checkout")
    planner = ScriptedPlanner(Action(kind="failover", target="postgres"), good)
    world = start("bad-deploy")
    graph = build_graph(planner, world, [], InMemorySaver())
    state = asyncio.run(graph.ainvoke({}, {"configurable": {"thread_id": "1"}}))
    assert "__interrupt__" not in state
    assert (state["status"], state["tried"]) == ("restored", ["rollback checkout"])
    assert planner.told == [[], ["failover postgres"]]


FIXABLE_PAIRS = [p for p in PAIRS if all(SCENARIOS[n].fixes for n in p)]


@pytest.mark.parametrize("names", FIXABLE_PAIRS, ids="+".join)
def test_two_faults_are_both_fixed_and_both_ticketed(names):
    state, world = asyncio.run(run(names, RunbookPlanner()))
    assert state["status"] == "restored"
    assert {t["team"] for t in state["tickets"]} == {SCENARIOS[n].team for n in names}
    assert world.made_worse == 0


def test_a_fixed_fault_is_still_ticketed_when_another_needs_a_person():
    state, _ = asyncio.run(run(("bad-deploy", "expired-certificate"), RunbookPlanner()))
    assert state["status"] == "needs_human"
    found = [(t["service"], t["team"], t["urgent"]) for t in state["tickets"]]
    assert found == [("checkout", "payments", False), ("gateway", "platform", True)]


def test_an_action_that_did_not_help_leaves_no_ticket():
    state, _ = asyncio.run(run(("spike-after-deploy",), RunbookPlanner()))
    assert state["tried"] == ["rollback catalog", "scale catalog to 6 replicas"]
    assert [t["causes"] for t in state["tickets"]] == [["Traffic is above capacity"]]


def test_policy_stops_repeats_and_long_runs():
    evidence = start("bad-deploy").evidence()
    action = Action(kind="rollback", target="checkout")
    assert rule(action, evidence, [str(action)], []).verdict == "deny"
    assert rule(action, evidence, [], [str(action)]).verdict == "deny"
    assert rule(action, evidence, ["a", "b", "c"], []).verdict == "deny"


def test_repeating_an_action_after_a_crash_changes_nothing():
    world = start("traffic-spike")
    world.apply(Action(kind="scale", target="catalog", replicas=6), key="attempt-0")
    minute = world.now
    world.apply(Action(kind="scale", target="catalog", replicas=6), key="attempt-0")
    assert (world.carried_out, world.now) == (1, minute)


def test_nothing_happens_to_the_database_until_an_engineer_approves():
    world = start("db-primary-lost")
    graph = build_graph(RunbookPlanner(), world, [], InMemorySaver())
    config = {"configurable": {"thread_id": "1"}}
    state = asyncio.run(graph.ainvoke({}, config))
    assert state["__interrupt__"][0].value["action"] == "failover postgres"
    assert world.primary_lost and not world.applied

    no = Command(resume={"approve": False, "engineer": "Farid"})
    state = asyncio.run(graph.ainvoke(no, config))
    assert state["status"] == "needs_human"
    assert state["tried"] == [] and world.primary_lost


def test_the_approver_sees_impact_and_how_to_undo_it():
    graph = build_graph(RunbookPlanner(), start("db-primary-lost"), [], InMemorySaver())
    state = asyncio.run(graph.ainvoke({}, {"configurable": {"thread_id": "1"}}))
    plan = state["__interrupt__"][0].value["plan"]
    assert plan["affects"][0] == "postgres"
    assert set(plan["affects"]) == {"postgres", "checkout", "billing", "catalog", "gateway"}
    assert "5 minutes" in plan["interruption"]
    assert "fail back" in plan["undo"]


def test_each_action_is_reported_with_its_plan_and_result():
    state, _ = asyncio.run(run(("spike-after-deploy",), RunbookPlanner()))
    first, second = state["sheets"]
    assert first["if_it_fails"] == "plan again, with 2 more to try"
    assert first["result"] == "30% of user requests failing before, 30% after"
    assert second["undo"] == "scale catalog back to 3 replicas"
    assert second["result"].endswith("0% after")
    assert "**Undo:** scale catalog back to 3 replicas" in report(state)


def test_assignment_uses_the_least_busy_then_the_backup_team():
    roster = [
        Engineer(name="Busy", team="data", open_incidents=2),
        Engineer(name="Free", team="data"),
        Engineer(name="Away", team="payments", available=False),
        Engineer(name="Backup", team="platform"),
    ]
    assert assign("data", roster).name == "Free"
    assert assign("payments", roster).name == "Backup"
    assert assign("payments", []) is None


class BrokenPlanner:
    async def plan(self, evidence, tried):
        raise NoUsablePlan("the API is down")


def test_an_unavailable_model_pages_a_person():
    state, world = asyncio.run(run(("bad-deploy",), BrokenPlanner()))
    assert state["status"] == "needs_human" and state["tickets"][0]["engineer"]
    assert not world.applied


def fake_claude(calls, stop_reason="end_turn", plan=None):
    async def parse(**request):
        calls.append(request)
        return SimpleNamespace(stop_reason=stop_reason, parsed_output=plan)

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def test_claude_sees_the_evidence_and_past_attempts():
    calls = []
    plan = Plan(cause="c", service="checkout", action=Action(kind="rollback", target="checkout"))
    planner = ClaudePlanner(fake_claude(calls, plan=plan))
    evidence = start("bad-deploy").evidence()
    assert asyncio.run(planner.plan(evidence, ["restart checkout"])) == plan
    sent = json.loads(calls[0]["messages"][0]["content"])
    assert sent == {"evidence": evidence, "already_tried": ["restart checkout"]}


def test_a_refusal_is_not_a_plan():
    planner = ClaudePlanner(fake_claude([], stop_reason="refusal"))
    with pytest.raises(NoUsablePlan):
        asyncio.run(planner.plan({}, []))


def test_api_pauses_for_approval_and_resumes_once(tmp_path):
    with TestClient(create_app(RunbookPlanner(), tmp_path)) as client:
        approve_once(client)


def approve_once(client):
    incident = client.post("/incidents", json={"scenario": "db-primary-lost"}).json()
    assert incident["status"] == "waiting_for_approval"
    url = f"/incidents/{incident['id']}/decision"
    yes = {"approve": True, "engineer": "Farid"}
    done = client.post(url, json=yes).json()
    assert (done["status"], done["tickets"][0]["engineer"]) == ("restored", "Farid")
    assert client.post(url, json=yes).status_code == 409
    assert client.post("/incidents/99/decision", json=yes).status_code == 404
    assert client.post("/incidents", json={"scenario": "nope"}).status_code == 422
