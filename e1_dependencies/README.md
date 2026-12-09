# E1: sequential ABCA tasks with dependencies

Standalone TypeScript reference implementation (no frameworks, in-memory DynamoDB model).
A task may declare `depends_on: string[]`. It is created in `WAITING_DEPENDENCIES` and starts only when
every predecessor is "finished" per the dependent's own `finish_condition`, starting from the predecessor's branch.

```
npm install
npm run typecheck   # tsc --noEmit, strict
npm test            # node --test (Node 24 native TS type stripping; erasable syntax only)
```

## Design

- **Per-task edges, not the Linear orchestration engine.** `depends_on` + `finish_condition` live on the task record.
- **Reverse-edge table** `DependencyEdgeTable` (PK `predecessor_task_id`, SK `dependent_task_id`, attr `user_id`).
  The task Put (`attribute_not_exists(task_id)`) and all edge Puts go in ONE `TransactWriteItems`, so a finishing
  task finds its dependents by key (Query), never by scanning TaskTable. Max 10 edges per task = one transaction.
- **Release = conditional update** `WAITING_DEPENDENCIES -> SUBMITTED` (`#status = :from`, like `transitionTask`).
  Only the winner calls `orchestrator.invoke`. Duplicate or concurrent stream deliveries cannot start a task twice.
- **`finish_condition`** (per dependent, default `checks_green`):
  | value | predecessor is finished when | dependent base |
  |---|---|---|
  | `pr_open` | COMPLETED with `pr_url` | predecessor branch |
  | `checks_green` | COMPLETED, `pr_url`, `build_passed === true` | predecessor branch |
  | `merged` | COMPLETED with `pr_url` and `pr_state === 'merged'` (from `onPrOutcome`) | repo default branch (`base_branch` undefined, no merge list) |

  Base selection reuses `selectBaseBranch` rules: 1 pred -> its branch; 2+ -> default + `merge_branches`.
  `checks_green` is deliberately stricter than ABCA's `isSuccess` (`build_passed !== false`): an absent flag never
  satisfies it. The dependent fails with `dependency_failed:<id>:no_build_check_ran (...use finish_condition "pr_open"
  for repos without a build step)`; a failed build gives `dependency_failed:<id>:build_failed`, a closed/missing PR
  under `merged` gives `:pr_closed` / `:pr_not_found`. Cascaded dependents get plain `dependency_failed:<id>`.
- **Branch must exist.** At release (not for `merged`) `git.branchExists(repo, branch)` is checked per predecessor.
  Missing -> dependent FAILED with `predecessor_branch_missing:<id>` and cascade. Never falls back to main
  (unlike `agent/src/repo.py:813-870`).
- **Cascade.** A predecessor that is FAILED/CANCELLED/TIMED_OUT, or finished in a way that can never satisfy the
  condition (no PR; `build_passed` not true for `checks_green`; PR closed-unmerged / `not_found` for `merged`),
  moves each WAITING dependent to FAILED `dependency_failed:<pred_id>`, then repeats for their dependents
  (iterative queue, conditional writes, idempotent; a redelivery also repairs a half-applied cascade).
  The first impossible predecessor fails the dependent; it does not wait for the others.
- **Create-time validation:** cap 10, no self / duplicate ids, each predecessor must exist, same `user_id`, same `repo`.
  Other-user and nonexistent predecessors return the identical `dependency_not_found` error (no existence leak).
  Cycle DFS runs through the store. Because edges are immutable and set only at create, a cycle is structurally
  impossible; the DFS is defense in depth (tested by seeding a cyclic store).
- **Create race.** After the transaction we re-evaluate readiness (write-then-check). If a predecessor finished
  before the edges existed, no stream event will ever arrive for it; the check releases (or fails) immediately.
  The conditional update makes the check/stream double release impossible.

```
                 create (no deps)
                        \
 create (deps) -> WAITING_DEPENDENCIES --all preds finished--> SUBMITTED -> HYDRATING -> RUNNING -> ... -> terminal
                        |         \
        pred can't finish /        \ user cancel
        or branch missing v         v
                     FAILED      CANCELLED
```
FAILED/CANCELLED of a waiting task cascades to its own dependents.

## Layout

`src/task-status.ts` (status mirror + new state), `src/types.ts`, `src/store.ts` (Store port + `InMemoryStore`
modelling conditional writes, `ConditionalCheckFailedException`, `TransactWriteItems`), `src/base-branch.ts`
(`selectBaseBranch` mirror), `src/dependencies.ts` (create, validate, evaluate, release, settle/cascade),
`src/sweep.ts` (stranded-task sweep), `src/handlers.ts` (`createTask`, `onTaskRecordChange`, `onPrOutcome`,
`sweepStranded`), `test/`, `support/harness.ts`.

## Stranded-task sweep

`sweepStranded` is a scheduled backstop (like `handlers/reconcile-stranded-orchestrations.ts`), reading the
`StatusIndex` GSI:

- **WAITING_DEPENDENCIES:** re-evaluates each waiting task. A predecessor that finished, failed or timed out while its
  stream event was lost gets the dependent released, or failed with cascade.
- **SUBMITTED with `released_at`** older than the grace period (default 5 min): a dependency-released task whose
  orchestrator start failed (the orchestrator would have moved it to HYDRATING or QUEUED). It is re-invoked under a
  conditional claim on `released_at`, so overlapping sweeps restart it once. A duplicate invoke of a slow start is a
  no-op, because the orchestrator's first write is the conditional SUBMITTED -> HYDRATING transition. After
  `maxStartAttempts` (default 3) it is FAILED with `orchestrator_start_failed:<n>_attempts`, and its dependents cascade.
- Root tasks (no `released_at`) are left to ABCA's existing `handlers/reconcile-stranded-tasks.ts`.

## Where this plugs into ABCA

| Concern | ABCA location (under `abca/cdk/src` unless noted) | Change |
|---|---|---|
| Status + transitions | `constructs/task-status.ts` | Add `WAITING_DEPENDENCIES` to `TaskStatus`, `PRE_ACTIVE_STATUSES`, and `VALID_TRANSITIONS` (-> SUBMITTED, FAILED, CANCELLED) |
| Task creation | `handlers/shared/create-task-core.ts` `createTaskCore` (~:141; branch ~:760, put ~:828, orchestrator ~:878) | Validate `depends_on`; replace the single put with a `TransactWriteItems` (task + edges); skip orchestrator invoke when waiting (PENDING_UPLOADS precedent); write-then-check release |
| Conditional transition | `handlers/shared/orchestrator.ts` `transitionTask` (~:221) | Reuse for release/fail; add `base_branch` / `merge_branches` to the attrs and pass them where `orchestrator.ts:844-853` already forwards them |
| Base branch | `handlers/shared/orchestration-base-branch.ts` `selectBaseBranch` | Call directly; do not copy |
| Completion signal | `handlers/orchestration-reconciler.ts` (`parseTerminalTaskRecord` ~:257), TaskTable DynamoDB stream | New 2nd stream consumer (a TaskTable stream has a low consumer limit, so check the slot) running `onTaskRecordChange`; or branch inside the existing one |
| PR merge signal | `handlers/sweep-pr-outcomes.ts` (`pr_outcome_recorded`) | Call `onPrOutcome` for `merged`/`closed` (it already writes `pr_state`) |
| Reverse-edge table | new construct under `constructs/` (+ stack wiring) | New DynamoDB table `DependencyEdgeTable` (PK/SK above); IAM for create-task and the new consumer (`TransactWriteItems`, `Query`, `UpdateItem`) |
| Branch check port | `handlers/shared/` GitHub client | Implement `branchExists` (GET `/repos/{o}/{r}/branches/{b}`) |
| Types | `handlers/shared/types.ts` (`TaskRecord` :159 has unused `depends_on` :441; `CreateTaskRequest` :872) | Add `finish_condition`, `base_branch`, `merge_branches`; request `depends_on`/`finish_condition` |
| Type mirrors | `cli/src/types.ts`, `web/src/core/api/types.ts` | Mirror; `scripts/check-types-sync.ts` fails otherwise (also on status list changes) |
| Stranded sweep | new scheduled Lambda next to `handlers/reconcile-stranded-orchestrations.ts` (construct + EventBridge schedule) | Run `sweepStranded`; needs `Query` on `StatusIndex` |
| Hardcoded status lists | `handlers/confirm-uploads.ts:116`, `handlers/shared/cancel-task-core.ts:105` (allow cancelling WAITING), `handlers/reconcile-concurrency.ts:31` (must NOT count WAITING as active), `handlers/reconcile-stranded-tasks.ts` | Audit each for the new status |
| Web | `web/src/.../StatusBadge.tsx:24` | Badge for the new status |

## Known limits

- The stranded sweep scans `StatusIndex` per run. Fine at this scale; page or shard the query for large volumes.
- `merged` depends on the hourly PR sweep: latency up to an hour; PRs the sweep does not follow (orchestrated tasks,
  no PR) never merge-release. `not_found` is treated as unsatisfiable.
- `branchExists` is checked before the claim, so a branch deleted between check and start is not caught; the agent
  side should also fail rather than fall back when the base is absent.
- A predecessor deleted/TTL-expired while a dependent waits fails the dependent (`dependency_failed`).
- Stream images are treated as hints; the store is re-read. The in-memory store is single-process; real DynamoDB
  adds throttling/retry behavior not modelled here. Cycle DFS is capped at 1000 nodes.
- Edges are immutable: no editing `depends_on` after create.
- Not built: the ABCA integration itself, the CLI/web mirrors, the CDK construct.
