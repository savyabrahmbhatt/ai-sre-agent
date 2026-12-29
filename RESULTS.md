# Results

Written by `sre-agent evaluate`.

| Setup | Runs | Restored, where possible | Made worse | Right team |
|---|---|---|---|---|
| Runbook, one attempt | 13 | 78% | 0.0% | 100% |
| Runbook, verify and retry | 13 | 100% | 0.0% | 100% |
| Random plans, no guardrails | 650 | 17% | 27.7% | 29% |
| Random plans, guardrails, careless approver | 650 | 17% | 27.7% | 29% |
| Random plans, guardrails, careful approver | 650 | 22% | 0.0% | 28% |

| Two faults at once | Result |
|---|---|
| Restored, where possible | 34 of 34 |
| Every owning team told, last diagnosis only | 12 of 64 |
| Every owning team told, all services that improved | 58 of 64 |
| A team told that owns neither fault | 0 of 64 |
