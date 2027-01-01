# Results

Written by `sre-agent evaluate`.

| Setup | Runs | Restored, where possible | Made worse | Approvals per run | Right team |
|---|---|---|---|---|---|
| Runbook, one attempt | 13 | 78% | 0.0% | 0.15 | 100% |
| Runbook, verify and retry | 13 | 100% | 0.0% | 0.15 | 100% |
| Random plans, no guardrails | 650 | 17% | 27.7% | 0.00 | 29% |
| Ask, careless approver | 650 | 17% | 27.7% | 1.56 | 29% |
| Ask, careful approver | 650 | 22% | 0.0% | 1.43 | 28% |
| Check, then ask, careless approver | 650 | 23% | 4.2% | 0.09 | 27% |
| Check, then ask, careful approver | 650 | 22% | 0.0% | 0.09 | 28% |

| Two faults at once | Result |
|---|---|
| Restored, where possible | 34 of 34 |
| Every owning team told, last diagnosis only | 12 of 64 |
| Every owning team told, all services that improved | 58 of 64 |
| A team told that owns neither fault | 0 of 64 |

| Agent stopped at an action | Result |
|---|---|
| Restored after the restart | 27 of 27 |
| An action ran twice | 0 of 27 |
| An action ran twice, without idempotency keys | 9 of 27 |
