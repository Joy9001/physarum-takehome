import { selectBaseBranch } from './base-branch.ts';
import { isConditionalCheckFailed } from './store.ts';
import type { Store, TaskPatch } from './store.ts';
import { TaskStatus, TERMINAL_STATUSES, VALID_TRANSITIONS } from './task-status.ts';
import type { TaskStatusType } from './task-status.ts';
import { DEFAULT_FINISH_CONDITION, FINISH_CONDITIONS } from './types.ts';
import type { CreateTaskRequest, DependencyEdge, FinishCondition, TaskRecord, UserContext } from './types.ts';

export const MAX_DEPENDS_ON = 10;
const MAX_GRAPH_NODES = 1000;

/** Injected ports. */
export interface Deps {
  readonly store: Store;
  readonly orchestrator: { invoke(taskId: string): Promise<void> };
  readonly git: { branchExists(repo: string, branch: string): Promise<boolean> };
  readonly clock: { now(): string };
  readonly newId: () => string;
  /** Repo default branch used for diamonds. Real code resolves it per repo. */
  readonly defaultBranch?: string;
}

export class DependencyError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.name = 'DependencyError';
    this.code = code;
  }
}

// One message for "missing" and "someone else's": no existence leak.
const notFound = () => new DependencyError('dependency_not_found', 'One or more dependencies were not found');

/** Mirrors orchestrator.ts `transitionTask`: conditional on `from`, throws on an invalid transition. */
export async function transitionTask(
  deps: Deps, taskId: string, from: TaskStatusType, to: TaskStatusType, extra: TaskPatch = {},
): Promise<void> {
  if (!VALID_TRANSITIONS[from].includes(to)) throw new Error(`Invalid transition: ${from} -> ${to}`);
  await deps.store.updateTask(taskId, from, { ...extra, status: to, updated_at: deps.clock.now() });
}

// ---------------------------------------------------------------- create

function slugify(s?: string): string {
  return (s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
}

/** Mirrors gateway.ts `generateBranchName`. */
export function generateBranchName(taskId: string, description?: string): string {
  return `bgagent/${taskId}/${slugify(description) || 'task'}`;
}

function validateShape(taskId: string, dependsOn: readonly string[], finish: FinishCondition): void {
  if (!Array.isArray(dependsOn) || dependsOn.some((d) => typeof d !== 'string' || d.length === 0)) {
    throw new DependencyError('invalid_depends_on', 'depends_on must be an array of task ids');
  }
  if (dependsOn.length > MAX_DEPENDS_ON) {
    throw new DependencyError('too_many_dependencies', `depends_on may list at most ${MAX_DEPENDS_ON} tasks`);
  }
  if (dependsOn.includes(taskId)) throw new DependencyError('self_dependency', 'A task cannot depend on itself');
  if (new Set(dependsOn).size !== dependsOn.length) {
    throw new DependencyError('duplicate_dependency', 'depends_on contains duplicates');
  }
  if (!FINISH_CONDITIONS.includes(finish)) {
    throw new DependencyError('invalid_finish_condition', `finish_condition must be one of ${FINISH_CONDITIONS.join(', ')}`);
  }
}

/** Defense in depth: edges are immutable so a cycle cannot form, but reject any we can see. */
async function assertAcyclic(store: Store, newTaskId: string, roots: readonly string[]): Promise<void> {
  const state = new Map<string, 'visiting' | 'done'>();
  const visit = async (id: string): Promise<void> => {
    if (id === newTaskId || state.get(id) === 'visiting') {
      throw new DependencyError('dependency_cycle', 'depends_on would create a dependency cycle');
    }
    if (state.get(id) === 'done') return;
    if (state.size >= MAX_GRAPH_NODES) {
      throw new DependencyError('dependency_graph_too_large', 'dependency graph is too large');
    }
    state.set(id, 'visiting');
    for (const d of (await store.getTask(id))?.depends_on ?? []) await visit(d);
    state.set(id, 'done');
  };
  for (const r of roots) await visit(r);
}

export async function createTask(
  deps: Deps, req: CreateTaskRequest, user: UserContext,
): Promise<{ task_id: string; status: TaskStatusType; branch_name: string }> {
  const { store } = deps;
  const taskId = deps.newId();
  const dependsOn = req.depends_on ?? [];
  const finish = req.finish_condition ?? DEFAULT_FINISH_CONDITION;
  validateShape(taskId, dependsOn, finish);

  for (const id of dependsOn) {
    const pred = await store.getTask(id);
    if (!pred || pred.user_id !== user.user_id) throw notFound();
    if (pred.repo !== req.repo) {
      throw new DependencyError('dependency_repo_mismatch', 'Dependencies must target the same repository');
    }
  }
  await assertAcyclic(store, taskId, dependsOn);

  const now = deps.clock.now();
  const waiting = dependsOn.length > 0;
  const record: TaskRecord = {
    task_id: taskId,
    user_id: user.user_id,
    repo: req.repo,
    status: waiting ? TaskStatus.WAITING_DEPENDENCIES : TaskStatus.SUBMITTED,
    task_description: req.task_description,
    branch_name: generateBranchName(taskId, req.task_description),
    ...(waiting ? { depends_on: [...dependsOn], finish_condition: finish } : {}),
    created_at: now,
    updated_at: now,
  };

  // Task + every reverse edge, all-or-nothing.
  await store.transactWrite([
    { kind: 'put-task', item: record },
    ...dependsOn.map((p): { kind: 'put-edge'; item: DependencyEdge } => ({
      kind: 'put-edge',
      item: { predecessor_task_id: p, dependent_task_id: taskId, user_id: user.user_id },
    })),
  ]);

  if (!waiting) {
    await deps.orchestrator.invoke(taskId); // roots behave exactly as today
    return { task_id: taskId, status: record.status, branch_name: record.branch_name };
  }

  // Write-then-check: a predecessor may have finished before our edges existed, in
  // which case no stream event will ever come for it. The conditional release makes
  // a concurrent stream-driven release harmless.
  const outcome = await evaluate(deps, taskId);
  if (outcome === 'failed') await settle(deps, taskId);
  const final = await store.getTask(taskId);
  return { task_id: taskId, status: final?.status ?? record.status, branch_name: record.branch_name };
}

// ---------------------------------------------------------------- release / fail

/** `never` carries an optional detail appended to `dependency_failed:<id>`. */
type Verdict = 'satisfied' | 'pending' | { never: string };
type EvalResult = 'released' | 'waiting' | 'failed' | 'lost' | 'noop';

export const NO_BUILD_CHECK_DETAIL =
  'no_build_check_ran (predecessor has no build result; use finish_condition "pr_open" for repos without a build step)';

/** Is predecessor `p` finished per the dependent's condition? `never` = can no longer be satisfied. */
function verdict(p: TaskRecord, cond: FinishCondition): Verdict {
  if (!TERMINAL_STATUSES.includes(p.status)) return 'pending';
  if (p.status !== TaskStatus.COMPLETED || !p.pr_url) return { never: '' };
  if (cond === 'pr_open') return 'satisfied';
  if (cond === 'checks_green') {
    // Strict on purpose: a missing build result is not a pass (ABCA's isSuccess treats it as one).
    if (p.build_passed === true) return 'satisfied';
    return { never: p.build_passed === false ? 'build_failed' : NO_BUILD_CHECK_DETAIL };
  }
  if (p.pr_state === 'merged') return 'satisfied';
  return p.pr_state === 'closed' || p.pr_state === 'not_found' ? { never: `pr_${p.pr_state}` } : 'pending';
}

async function failWaiting(deps: Deps, task: TaskRecord, reason: string): Promise<EvalResult> {
  try {
    await transitionTask(deps, task.task_id, TaskStatus.WAITING_DEPENDENCIES, TaskStatus.FAILED, {
      error_message: reason,
    });
    return 'failed';
  } catch (err) {
    if (isConditionalCheckFailed(err)) return 'lost';
    throw err;
  }
}

/** Decide what should happen to one dependent now. Idempotent; safe to call from anywhere. */
export async function evaluate(deps: Deps, taskId: string): Promise<EvalResult> {
  const task = await deps.store.getTask(taskId);
  if (!task) return 'noop';
  if (task.status !== TaskStatus.WAITING_DEPENDENCIES) {
    // Already failed/cancelled (maybe by a crashed earlier run): still propagate onward.
    return TERMINAL_STATUSES.includes(task.status) && task.status !== TaskStatus.COMPLETED ? 'failed' : 'noop';
  }
  const cond = task.finish_condition ?? DEFAULT_FINISH_CONDITION;
  const preds: TaskRecord[] = [];
  let pending = false;
  for (const pid of task.depends_on ?? []) {
    const p = await deps.store.getTask(pid);
    const v: Verdict = p ? verdict(p, cond) : { never: '' };
    if (typeof v === 'object') {
      return failWaiting(deps, task, `dependency_failed:${pid}${v.never ? `:${v.never}` : ''}`);
    }
    if (v === 'pending') pending = true;
    else preds.push(p!);
  }
  if (pending) return 'waiting';
  return release(deps, task, preds, cond);
}

async function release(deps: Deps, task: TaskRecord, preds: TaskRecord[], cond: FinishCondition): Promise<EvalResult> {
  let patch: TaskPatch = {}; // `merged`: base_branch undefined => repo default branch, no merge list
  if (cond !== 'merged') {
    // Never fall back to the default branch (agent/src/repo.py would silently do so).
    for (const p of preds) {
      if (!(await deps.git.branchExists(task.repo, p.branch_name))) {
        return failWaiting(deps, task, `predecessor_branch_missing:${p.task_id}`);
      }
    }
    const sel = selectBaseBranch({
      predecessors: preds.map((p) => ({ sub_issue_id: p.task_id, branch_name: p.branch_name })),
      defaultBranch: deps.defaultBranch,
    });
    patch = {
      base_branch: sel.base_branch,
      merge_branches: sel.merge_branches.length ? [...sel.merge_branches] : undefined,
    };
  }
  try {
    // The single serialization point: only one caller wins WAITING -> SUBMITTED.
    await transitionTask(deps, task.task_id, TaskStatus.WAITING_DEPENDENCIES, TaskStatus.SUBMITTED, {
      ...patch,
      released_at: deps.clock.now(),
      start_attempts: 1,
    });
  } catch (err) {
    if (isConditionalCheckFailed(err)) return 'lost';
    throw err;
  }
  await deps.orchestrator.invoke(task.task_id); // winner only
  return 'released';
}

/**
 * A task changed (terminal state, or PR outcome): re-evaluate its dependents, and
 * iteratively cascade through the dependents of any that were failed. Idempotent.
 */
export async function settle(deps: Deps, rootTaskId: string): Promise<void> {
  const queue = [rootTaskId];
  const seen = new Set<string>();
  for (let id = queue.shift(); id !== undefined; id = queue.shift()) {
    if (seen.has(id)) continue;
    seen.add(id);
    for (const edge of await deps.store.queryDependents(id)) {
      if ((await evaluate(deps, edge.dependent_task_id)) === 'failed') queue.push(edge.dependent_task_id);
    }
  }
}
