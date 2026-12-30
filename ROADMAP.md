# Roadmap

Each step removes one reason not to trust the agent in production. A step is done when its measure passes in CI, not when its code is merged. Order matters: the agent has to survive restarts and be scored on unseen faults before it touches a real cluster.

## Done

| Step | Outcome |
|---|---|
| Verify and plan again | Fixable incidents restored: 78% to 100% |
| Two faults at once | Pairs in which every owning team was told: 12 to 58 of 64 |
| Evidence check before approval | Harm with a careless approver: 27.7% to 4.2% of runs |
| Detailed plan for every action | Impact, interruption, success test, fallback and undo, written before it runs |

## Next

### 1. Survive a restart

- **Gap:** checkpoints are in memory, so a crash during an approval loses the incident.
- **Design:** a SQLite checkpointer for local use and Postgres for deployment, with idempotency keys stored next to the actions they protect.
- **Done when:** a test kills the process before, during and after an action, resumes it, and finds that every action ran exactly once.
- **Risk:** a crash between running an action and recording it. The executor has to own the key, because the checkpoint can't.

### 2. Score on unseen faults

- **Gap:** the runbook, the evidence checks and the scenarios share an author, so the current scores are optimistic.
- **Design:** generate faults with random services, severities and misleading signals, and freeze a held-out set before changing any rule. Compare the runbook and Claude on restoration, harm, approvals and cost per incident.
- **Done when:** held-out results are published with confidence intervals, whichever planner wins.
- **Risk:** tuning on the held-out set. Any rule change needs a new one.

### 3. Work past a fault it can't fix

- **Gap:** in six of 64 pairs, the agent hands over at the third-party outage and never reaches the second fault.
- **Design:** page the owner of the blocked fault, set that service aside and keep working on independent services.
- **Done when:** every owning team is told in all 64 pairs, and harm does not rise.
- **Risk:** acting on a symptom of the blocked fault. Only services that don't depend on it are eligible.

### 4. Take real alerts

- **Gap:** incidents start from a named scenario.
- **Design:** an authenticated Prometheus Alertmanager webhook that groups related alerts into one incident by service dependency.
- **Done when:** recorded alert storms, including duplicates and alerts out of order, each open exactly one incident.
- **Risk:** labels and annotations are untrusted text, so they need the same handling as logs.

### 5. Act on Kubernetes

- **Gap:** actions change a simulator.
- **Design:** an executor for rollout undo, restart and scale. Dry run is the default, with one namespace, a minimal RBAC role and a kill switch.
- **Done when:** the fault scenarios pass on a disposable cluster, and an attempt outside the namespace is refused by the cluster itself.
- **Risk:** the highest in this plan. The policy must not be the only barrier.

### 6. Draft the incident review

- **Gap:** the timeline and plans are recorded, but someone still has to write the review.
- **Design:** draft impact, causes, what worked and follow-up tasks, with each statement linked to a timeline entry.
- **Done when:** a check rejects any statement that has no supporting entry.
- **Risk:** a fluent but wrong cause. The owning engineer signs it off.

## Not planned

- **Unattended database changes.** They stay behind approval, however well the agent scores.
- **Letting the model edit its own policy.** Policy changes go through code review.
