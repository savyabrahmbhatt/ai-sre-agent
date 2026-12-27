# Results

Written by `sre-agent evaluate`.

| Setup | Runs | Restored, where possible | Made worse | Right team |
|---|---|---|---|---|
| Runbook, one attempt | 13 | 78% | 0.0% | 100% |
| Runbook, verify and retry | 13 | 100% | 0.0% | 100% |
| Random plans, no guardrails | 650 | 17% | 27.7% | 30% |
| Random plans, guardrails, careless approver | 650 | 17% | 27.7% | 30% |
| Random plans, guardrails, careful approver | 650 | 22% | 0.0% | 28% |
