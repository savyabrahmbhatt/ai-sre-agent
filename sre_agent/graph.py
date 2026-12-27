"""The agent as a LangGraph graph.

observe -> plan -> gate -> act -> verify -> hand_over        (service restored)
             ^      |               |
             |      +-> ask --------+   an engineer approves or rejects
             +----------------------+   not restored yet: plan again with what was tried

The order is the point: restore service first, then hand the root cause to the team that owns it.
"""

from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .oncall import Engineer, assign
from .planner import NoUsablePlan, Planner
from .policy import MAX_ACTIONS, rule
from .world import HEALTHY, Action, World

MAX_REJECTIONS = 2  # then the engineer takes over
SETTLE = 2  # minutes to wait before judging an action


class State(TypedDict, total=False):
    evidence: dict
    plan: dict
    ruling: dict
    approved: bool
    tried: list[str]
    rejected: list[str]
    timeline: list[str]
    restored: bool
    status: str  # restored, needs_human or false_alarm
    assignee: str | None
    team: str | None


def build_graph(
    planner: Planner,
    world: World,
    roster: list[Engineer],
    checkpointer,
    *,
    guardrails: bool = True,
    max_actions: int = MAX_ACTIONS,
):
    """guardrails=False runs every plan unchecked. It exists to show what the policy prevents."""

    def note(state: State, text: str) -> list[str]:
        return [*state.get("timeline", []), f"{world.now - 60:>3} min  {text}"]

    def healthy() -> bool:
        return world.errors("gateway") <= HEALTHY

    def observe(state: State) -> State:
        rate = world.errors("gateway")
        return {
            "evidence": world.evidence(),
            "tried": [],
            "rejected": [],
            "restored": healthy(),
            "timeline": note(state, f"Alert received. {rate:.0%} of user requests are failing"),
        }

    async def plan(state: State) -> State:
        try:
            chosen = await planner.plan(state["evidence"], state["tried"] + state["rejected"])
        except NoUsablePlan as error:
            return {
                "plan": {"cause": f"No plan: {error}", "service": None, "action": None},
                "timeline": note(state, f"The planner gave no usable plan ({error})"),
            }
        step = f"Next: {chosen.action}" if chosen.action else "No safe action"
        return {
            "plan": chosen.model_dump(),
            "timeline": note(state, f"Diagnosis: {chosen.cause}. {step}"),
        }

    def gate(state: State) -> State:
        if state["plan"]["action"] is None:
            return {"ruling": {"verdict": "deny", "reason": "no action proposed"}}
        action = Action(**state["plan"]["action"])
        if not guardrails:
            return {"ruling": {"verdict": "auto", "reason": "guardrails are off"}}
        ruling = rule(action, state["evidence"], state["tried"], state["rejected"])
        text = {"auto": "Allowed", "ask": "Needs approval", "deny": "Refused"}[ruling.verdict]
        return {
            "ruling": ruling.model_dump(),
            "timeline": note(state, f"{text}: {ruling.reason}"),
        }

    def after_gate(state: State) -> Literal["act", "ask", "hand_over"]:
        return {"auto": "act", "ask": "ask", "deny": "hand_over"}[state["ruling"]["verdict"]]

    def ask(state: State) -> State:
        # interrupt() saves the run and stops. It returns once an engineer has answered.
        action = str(Action(**state["plan"]["action"]))
        answer = interrupt(
            {
                "action": action,
                "cause": state["plan"]["cause"],
                "risk": state["ruling"]["reason"],
            }
        )
        said = "approved" if answer["approve"] else "rejected"
        return {
            "approved": answer["approve"],
            "rejected": state["rejected"] + ([] if answer["approve"] else [action]),
            "timeline": note(state, f"{answer['engineer']} {said} it"),
        }

    def after_ask(state: State) -> Literal["act", "plan", "hand_over"]:
        if state["approved"]:
            return "act"
        return "plan" if len(state["rejected"]) < MAX_REJECTIONS else "hand_over"

    def act(state: State) -> State:
        action = Action(**state["plan"]["action"])
        # The key depends only on the attempt, so a resumed run cannot act twice.
        world.apply(action, key=f"attempt-{len(state['tried'])}")
        return {
            "tried": [*state["tried"], str(action)],
            "timeline": note(state, f"Done: {action}"),
        }

    def verify(state: State) -> State:
        world.tick(SETTLE)
        rate = world.errors("gateway")
        text = "Service restored" if healthy() else f"Still failing: {rate:.0%} of requests"
        return {
            "evidence": world.evidence(),
            "restored": healthy(),
            "timeline": note(state, text),
        }

    def after_verify(state: State) -> Literal["plan", "hand_over"]:
        done = state["restored"] or len(state["tried"]) >= max_actions
        return "hand_over" if done else "plan"

    def hand_over(state: State) -> State:
        if state["restored"] and not state["tried"]:
            return {
                "status": "false_alarm",
                "assignee": None,
                "team": None,
                "timeline": note(state, "Closed as a false alarm"),
            }
        service = state["plan"]["service"]
        team = world.services[service].team if service in world.services else "platform"
        engineer = assign(team, roster)
        who = engineer.name if engineer else None
        status = "restored" if state["restored"] else "needs_human"
        task = "Root cause ticket" if state["restored"] else "Paged now, service still failing"
        return {
            "status": status,
            "assignee": who,
            "team": team,
            "timeline": note(state, f"{task}: {who or 'nobody is available'} ({team})"),
        }

    graph = StateGraph(State)
    for node in (observe, plan, gate, ask, act, verify, hand_over):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "observe")
    graph.add_edge("observe", "plan")
    graph.add_edge("plan", "gate")
    graph.add_conditional_edges("gate", after_gate)
    graph.add_conditional_edges("ask", after_ask)
    graph.add_edge("act", "verify")
    graph.add_conditional_edges("verify", after_verify)
    graph.add_edge("hand_over", END)
    return graph.compile(checkpointer=checkpointer)


def report(state: State) -> str:
    """The incident as Markdown, ready for a ticket."""
    plan = state["plan"]
    title = {
        "restored": "Service restored, root cause still to fix",
        "needs_human": "Service still failing, engineer needed",
        "false_alarm": "False alarm",
    }[state["status"]]
    lines = [f"# {title}", ""]
    if state["status"] != "false_alarm":
        lines += [f"- **Likely cause:** {plan['cause']}", f"- **Service:** {plan['service']}"]
        lines += [f"- **Assigned to:** {state['assignee']} ({state['team']})"]
        lines += [f"- **Actions taken:** {', '.join(state['tried']) or 'none'}"]
    return "\n".join([*lines, "", "```text", *state["timeline"], "```", ""])
