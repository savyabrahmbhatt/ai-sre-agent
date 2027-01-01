"""The agent as a LangGraph graph.

observe -> plan -> gate -> act -> verify -> hand_over        (service restored)
             ^      |               |
             +------+               |   the evidence rules the action out: plan again
             |      +-> ask --------+   an engineer approves or rejects
             +----------------------+   not restored yet: plan again with what was tried

The order is the point: restore service first, then hand each root cause to the team that owns it.
Two faults can overlap, so every service that an action helped gets a ticket, not only the last.
"""

from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .oncall import Engineer, assign
from .planner import NoUsablePlan, Planner
from .policy import MAX_ACTIONS, rule
from .runsheet import SETTLE, RunSheet, render, write
from .world import HEALTHY, Action, World

MAX_REJECTIONS = 2  # by the evidence or an engineer, then a person takes over
HELPED = 0.005  # smallest drop in a service's error rate that counts as progress


class State(TypedDict, total=False):
    evidence: dict
    plan: dict
    ruling: dict
    approved: bool
    sheets: list[dict]  # the detailed plan for each action that ran, with its result
    tried: list[str]
    rejected: list[str]
    timeline: list[str]
    restored: bool
    status: str  # restored, needs_human or false_alarm
    causes: list[dict]  # a cause and its service, for each action that helped
    tickets: list[dict]  # one for each service at fault, with its causes and an engineer


def build_graph(
    planner: Planner,
    world: World,
    roster: list[Engineer],
    checkpointer,
    *,
    guardrails: bool = True,
    check_evidence: bool = True,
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
            "causes": [],
            "sheets": [],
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
        ruling = rule(
            action,
            state["evidence"],
            state["tried"],
            state["rejected"],
            check_evidence=check_evidence,
        )
        text = {
            "auto": "Allowed",
            "ask": "Needs approval",
            "unsupported": "Not supported by the evidence",
            "deny": "Refused",
        }[ruling.verdict]
        skip = [str(action)] if ruling.verdict == "unsupported" else []
        return {
            "ruling": ruling.model_dump(),
            "rejected": state["rejected"] + skip,
            "timeline": note(state, f"{text}: {ruling.reason}"),
        }

    def after_gate(state: State) -> Literal["act", "ask", "plan", "hand_over"]:
        verdict = state["ruling"]["verdict"]
        if verdict == "unsupported":
            return plan_again(state)
        return {"auto": "act", "ask": "ask", "deny": "hand_over"}[verdict]

    def plan_again(state: State) -> Literal["plan", "hand_over"]:
        return "plan" if len(state["rejected"]) < MAX_REJECTIONS else "hand_over"

    def sheet(state: State) -> RunSheet:
        left = max_actions - len(state["tried"]) - 1
        plan = state["plan"]
        return write(Action(**plan["action"]), plan["cause"], state["evidence"], left)

    def ask(state: State) -> State:
        # interrupt() saves the run and stops. It returns once an engineer has answered.
        action = str(Action(**state["plan"]["action"]))
        answer = interrupt(
            {
                "action": action,
                "cause": state["plan"]["cause"],
                "risk": state["ruling"]["reason"],
                "plan": sheet(state).model_dump(exclude={"result"}),
            }
        )
        said = "approved" if answer["approve"] else "rejected"
        return {
            "approved": answer["approve"],
            "rejected": state["rejected"] + ([] if answer["approve"] else [action]),
            "timeline": note(state, f"{answer['engineer']} {said} it"),
        }

    def after_ask(state: State) -> Literal["act", "plan", "hand_over"]:
        return "act" if state["approved"] else plan_again(state)

    def act(state: State) -> State:
        action = Action(**state["plan"]["action"])
        # The key depends only on the attempt, so a resumed run cannot act twice.
        world.apply(action, key=f"attempt-{len(state['tried'])}")
        return {
            "tried": [*state["tried"], str(action)],
            "sheets": [*state["sheets"], sheet(state).model_dump()],
            "timeline": note(state, f"Done: {action}"),
        }

    def verify(state: State) -> State:
        world.wait(SETTLE)
        rate = world.errors("gateway")
        text = "Service restored" if healthy() else f"Still failing: {rate:.0%} of requests"
        before, after = state["evidence"], world.evidence()
        cause, service = state["plan"]["cause"], state["plan"]["service"]
        helped = service in world.services and (
            before["services"][service]["error_rate"] - after["services"][service]["error_rate"]
            > HELPED
        )
        failing = before["services"]["gateway"]["error_rate"]
        result = f"{failing:.0%} of user requests failing before, {rate:.0%} after"
        return {
            "evidence": after,
            "sheets": [*state["sheets"][:-1], {**state["sheets"][-1], "result": result}],
            "causes": state["causes"] + ([{"cause": cause, "service": service}] if helped else []),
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
                "tickets": [],
                "timeline": note(state, "Closed as a false alarm"),
            }
        last = {"cause": state["plan"]["cause"], "service": state["plan"]["service"]}
        by_service: dict[str | None, list[str]] = {}
        for found in [*state["causes"], last]:
            causes = by_service.setdefault(found["service"], [])
            if found["cause"] not in causes:
                causes.append(found["cause"])

        tickets, timeline = [], state["timeline"]
        for name, causes in by_service.items():
            service = world.services.get(name)
            team = service.team if service else "platform"
            engineer = assign(team, roster)
            who = engineer.name if engineer else None
            urgent = name == last["service"] and not state["restored"]
            tickets.append(
                {"service": name, "causes": causes, "team": team, "engineer": who, "urgent": urgent}
            )
            task = "Paged now, service still failing" if urgent else "Root cause ticket"
            text = f"{task}: {who or 'nobody is available'} ({team})"
            timeline = note({"timeline": timeline}, text)
        return {
            "status": "restored" if state["restored"] else "needs_human",
            "tickets": tickets,
            "timeline": timeline,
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
    title = {
        "restored": "Service restored, root cause still to fix",
        "needs_human": "Service still failing, engineer needed",
        "false_alarm": "False alarm",
    }[state["status"]]
    lines = [f"# {title}", ""]
    for t in state["tickets"]:
        now = " Still failing." if t["urgent"] else ""
        causes = ". ".join(t["causes"])
        lines.append(f"- **{t['service']}:** {causes}.{now} For {t['engineer']} ({t['team']})")
    if state["tickets"]:
        lines.append(f"- **Actions taken:** {', '.join(state['tried']) or 'none'}")
    for done in state["sheets"]:
        lines += ["", render(RunSheet(**done))]
    return "\n".join([*lines, "", "### Timeline", "", "```text", *state["timeline"], "```", ""])
