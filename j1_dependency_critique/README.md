# J1: critique of "depends_on + a cron that starts ready tasks"

The AI tool's proposal: add a `depends_on` list to each task, and run a scheduled function every minute that scans
all tasks and starts any whose dependencies are `COMPLETED`.

`src/naive.ts` is a deliberate, minimal reproduction of that design (in-memory table, full scan, unconditional
`PENDING -> RUNNING` write, no PR/build/branch checks). `test/critique.test.ts` runs three checks against it and
against our real implementation in `../e1_dependencies`. Each test asserts the check **bites naive** and **passes E1**,
so `npm test` is green while showing why naive is wrong. Naive's violations print as test diagnostics.

| Check | What it catches | Naive | E1 |
|---|---|---|---|
| 1. Double start | Two overlapping scans (or a duplicate stream event) both read B as ready, both write `RUNNING`, both invoke. No conditional write. | B invoked 2x | B invoked 1x (conditional `WAITING_DEPENDENCIES -> SUBMITTED`, only the winner invokes) |
| 2. COMPLETED is not ready | `COMPLETED` is only "the agent stopped". Starts B when A's build failed, A has no PR, or the dependent wanted `merged` and the PR is open. Also never picks a base branch, so B would start from main, not A's work. | starts B in all three cases, no `base_branch` | B FAILED `dependency_failed:A:build_failed` / `dependency_failed:A`, or kept WAITING for `merged`; happy path starts B once with `base_branch === A.branch_name` |
| 3a. Failed predecessor | A FAILED, B depends on A, C on B. Nothing ever resolves them. | B and C PENDING forever, no reason | B FAILED `dependency_failed:A`, C FAILED `dependency_failed:B` (cascade) |
| 3b. Scan cost | Every tick reads the whole table, even when idle. Seeded with 1000 unrelated finished tasks. | 1002 rows per tick (idle and release) | 3 rows to release B |

## Honest caveat

E1's number above is the primary path: the stream consumer (`onTaskRecordChange`) finds dependents by key through the
reverse-edge table. E1's backstop `sweepStranded` is not free: it queries the `StatusIndex` for `WAITING_DEPENDENCIES`
(and stale `SUBMITTED`) tasks, so each run costs O(waiting tasks), not O(1). That is bounded by waiting tasks, not by
all tasks ever created, and it only runs as a backstop for lost events.

## Run

```
cd j1_dependency_critique; npm install; npm run typecheck; npm test
```
