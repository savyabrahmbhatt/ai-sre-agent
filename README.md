# AI Site Reliability Engineer

[![CI](https://github.com/savyabrahmbhatt/ai-sre-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/savyabrahmbhatt/ai-sre-agent/actions/workflows/ci.yml)
![LangGraph 1.x](https://img.shields.io/badge/LangGraph-1.x-1c3c3c?logo=langgraph&logoColor=white)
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
  G -->|not supported by the evidence| P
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

![Share of runs in which an action made the outage worse: 27.7% with no guardrails, 27.7% when a careless approver is asked about every risky action, 4.2% when the evidence is checked first, and 0% with a careful approver.](docs/guardrails.svg)

**An approval gate is only as good as the approver, so the agent asks less.** I replaced the planner with random actions to stress the policy. No harmful action ran automatically, but with an approver who accepts everything, the harm rate matched having no guardrails at all.

The agent now checks each risky action against the evidence first. It rules out a database failover when errors don't start in the database, for example, and plans again. With the same careless approver, harm fell from 27.7% to 4.2% of runs, and approval requests from 1.56 to 0.09 per run. No correct fix was blocked in any single fault or pair of faults. What still gets through is a plausible but wrong action on a database that really is failing.

I wrote these checks after seeing which actions did harm, and tested them on the same scenarios, so expect a smaller gain on unseen incidents.

**Verification recovers from a wrong first guess.** Limited to one attempt, the runbook restored 78% of fixable incidents. It blamed an unrelated recent deploy in the other two. Checking the result and planning again restored all of them.

The runbook and the scenarios were written together, so its 100% shows the loop works, not how it would do on unseen incidents. Claude has not been scored yet. All numbers are in [RESULTS.md](RESULTS.md), and CI reproduces them on every push.

### Two faults at once

![When two faults overlapped, tickets based on the last diagnosis told every owning team in 12 of 64 cases. Tickets for every service that improved did so in 58 of 64.](docs/overlap.svg)

**A green dashboard hid the second root cause.** I ran all 64 pairs of different faults. The control loop restored service in all 34 pairs that actions could fix, but the first version raised one ticket, for its last diagnosis. The other cause was mitigated and then forgotten. The agent now compares each service's error rate before and after every action, and raises a ticket for each service that improved.

The remaining six pairs all involve the third-party outage. The runbook hands over as soon as it meets a fault it can't fix, so it never reaches the second one.

### Stopped in the middle of an action

**No action ran twice.** I stopped the agent before, during and after an action in each of the nine fixable incidents, then reopened everything from disk. All 27 runs restored service, and every action ran once. Without idempotency keys, 9 of the 27 ran an action twice, and repeating a database failover took a healthy database down.

The dangerous moment is after production has changed but before the agent has recorded it. No checkpoint can cover that gap, so production stores the key in the same write as the change. Separate tests kill the whole process with `SIGKILL` at the same three points.

## Design decisions

- **Mitigate, then diagnose.** The agent stops user impact first. The root cause becomes a ticket with the full timeline.
- **Risk policy as code.** Undoing a recent deploy or flag, restarting a stateless service and scaling up to double are automatic. Database changes, old deploys and scaling down need approval. Unknown targets, repeats and a fourth attempt are refused. A risky action that the evidence contradicts is planned again instead of being put to an engineer. See [`policy.py`](sre_agent/policy.py).
- **A run sheet for every action.** Before anything changes, code works out who is affected, how long it takes, what success means, the fallback and how to undo it. The approver sees it first, and the incident report adds the measured result. See [`runsheet.py`](sre_agent/runsheet.py).
- **Durable incidents.** LangGraph's `interrupt()` checkpoints the run to SQLite while it waits, so no process blocks on a person. Unfinished incidents resume when the API starts.
- **Synchronous checkpoints.** A plan is on disk before its action runs. Otherwise a restart could ask the model again and get a different action for the same attempt.
- **Idempotent actions.** Each attempt has a stable key. Replaying it changes nothing, and using the key for a different action raises an error. See [`recovery.py`](sre_agent/recovery.py).
- **Untrusted telemetry.** Log lines can carry injected instructions. The planner can only return one of five typed actions, and the policy applies to whatever it proposes.
- **Fail towards a person.** If Claude is unreachable, refuses or returns an invalid plan, the incident is paged to an engineer.
- **Ownership routing.** Each service at fault gets a ticket, which goes to the least-loaded available engineer on the owning team, with a backup team behind them.

## Run it

```bash
pip install -e ".[dev]"
sre-agent run db-primary-lost      # asks you to approve a database failover
sre-agent run bad-deploy --claude  # needs ANTHROPIC_API_KEY
sre-agent evaluate                 # reproduces the table
uvicorn sre_agent.api:app          # POST /incidents, GET /incidents/{id}, POST /incidents/{id}/decision
pytest
```

## Limitations

The [roadmap](ROADMAP.md) says how each gap will be closed and measured.

- Production is a simulator, and its on-call roster is example data. Kubernetes, Prometheus and PagerDuty adapters are not built.
- State is in SQLite files, so it supports one agent process. Running several needs a shared store such as Postgres.
- Exactly-once actions depend on production accepting an idempotency key. The simulator does, but many real APIs do not.
- The API has no authentication, so it must not be exposed as it is.
- An action is credited when error rates fall after it. A fault hidden behind a larger one in the same service can be missed, and a recovery by coincidence would be credited wrongly.

Built with AI coding tools.
