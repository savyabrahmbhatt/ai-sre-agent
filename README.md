# AI Site Reliability Engineer

[![CI](https://github.com/savyabrahmbhatt/ai-sre-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/savyabrahmbhatt/ai-sre-agent/actions/workflows/ci.yml)
![LangGraph 1.x](https://img.shields.io/badge/LangGraph-1.x-1c3c3c?logo=langgraph&logoColor=white)
![Claude structured outputs](https://img.shields.io/badge/Claude-structured_outputs-d97757?logo=claude&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white)
[![MIT licence](https://img.shields.io/badge/licence-MIT-555)](LICENSE)

**An incident-response agent that restores service first, needs an engineer's approval for risky changes, and assigns the root cause to the team that owns it.**

An LLM that can change production will sometimes be confidently wrong. Here the planner only proposes an action. Deterministic code decides whether that action runs, waits for an engineer or is refused, and every action is verified against the user-facing error rate.

## Control loop

```mermaid
flowchart LR
  A[Alert] --> O[Observe] --> P[Plan<br/>Claude or runbook] --> G{Policy gate}
  G -->|low risk| X[Act]
  G -->|risky| H[Engineer approves] --> X
  G -->|refused| D[Hand over]
  H -->|rejected| P
  X --> V{Service restored?}
  V -->|no| P
  V -->|yes, or 3 attempts| D
  D --> T[Assign to the owning team]
```

## Results

The evaluation runs 13 fault scenarios against a simulated five-service system: bad deploys and flags, a memory leak, traffic spikes, database failures, a third-party outage, an expired certificate and a false alarm. An action can fix nine of them. Three need a person, and one is not an incident.

![Harmful actions reached production in 28% of runs without guardrails, and in the same 28% when the approver accepted everything. A careful approver brought it to zero.](docs/guardrails.svg)

**The approval gate is only as good as the approver.** I replaced the planner with random actions to stress the policy. Every harmful action was routed to an engineer, and none ran automatically. With an approver who accepts everything, the harm rate was the same as with no guardrails at all, so approval fatigue is a real failure mode of this design.

**Verification beats a better first guess.** Limited to one attempt, the runbook restored 78% of fixable incidents. It blamed an unrelated recent deploy in the other two. Checking the result and planning again restored all of them.

The runbook and the scenarios were written together, so its 100% shows the loop works, not how it would do on unseen incidents. Claude has not been scored yet. All numbers are in [RESULTS.md](RESULTS.md), and CI reproduces them on every push.

## Design decisions

- **Mitigate, then diagnose.** The agent stops user impact with a reversible action. The root cause becomes a ticket with the full timeline.
- **Risk policy as code.** Undoing a recent deploy or flag, restarting a stateless service and scaling up to double are automatic. Database changes, old deploys and scaling down need approval. Unknown targets, repeats and a fourth attempt are refused. See [`policy.py`](sre_agent/policy.py).
- **Durable approvals.** LangGraph's `interrupt()` checkpoints the run while it waits, so no process blocks on a person.
- **Idempotent actions.** Each attempt has a stable key, so replaying it after a crash changes nothing.
- **Untrusted telemetry.** Log lines can carry injected instructions. The planner can only return one of five typed actions, and the policy applies to whatever it proposes.
- **Fail towards a person.** If Claude is unreachable, refuses or returns an invalid plan, the incident is paged to an engineer.
- **Ownership routing.** Incidents go to the least-loaded available engineer on the owning team, with a backup team behind them.

## Run it

```bash
pip install -e ".[dev]"
sre-agent run db-primary-lost      # asks you to approve a database failover
sre-agent run bad-deploy --claude  # needs ANTHROPIC_API_KEY
sre-agent evaluate                 # reproduces the table
uvicorn sre_agent.api:app          # POST /incidents, POST /incidents/{id}/decision
pytest
```

## Limitations

- Production is a simulator, and its on-call roster is example data. Kubernetes, Prometheus and PagerDuty adapters are not built.
- Checkpoints are in memory. A real deployment needs a persistent checkpointer such as Postgres.
- The API has no authentication, so it must not be exposed as it is.
- It handles one incident at a time per system. Two overlapping faults are not tested.

Built with AI coding tools.
