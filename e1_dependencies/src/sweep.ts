import { evaluate, settle, transitionTask } from './dependencies.ts';
import type { Deps } from './dependencies.ts';
import { isConditionalCheckFailed } from './store.ts';
import { TaskStatus } from './task-status.ts';
import type { TaskRecord } from './types.ts';

/** Scheduled backstop, like ABCA's handlers/reconcile-stranded-orchestrations.ts. */
export interface SweepOptions {
  /** A released task still SUBMITTED after this long never started. Default 5 min. */
  readonly startGraceMs?: number;
  /** Total orchestrator start attempts (including the release) before failing. Default 3. */
  readonly maxStartAttempts?: number;
}

export interface SweepResult {
  readonly released: string[];
  readonly failed: string[];
  readonly restarted: string[];
}

/**
 * 1. WAITING_DEPENDENCIES: re-evaluate every waiting task. Catches a predecessor that finished,
 *    failed or timed out while its stream event was lost (release, or fail + cascade).
 * 2. SUBMITTED with `released_at`: a dependency-released task the orchestrator never moved on
 *    (it would be HYDRATING/QUEUED/...). Re-invoke under a conditional claim on `released_at`, so
 *    concurrent sweeps start it once; after `maxStartAttempts`, fail it and cascade.
 *    Roots (no `released_at`) are left to ABCA's own reconcile-stranded-tasks.ts.
 * Idempotent: every write is conditional, so overlapping runs and the stream consumer are safe.
 */
export async function sweepStranded(deps: Deps, opts: SweepOptions = {}): Promise<SweepResult> {
  const grace = opts.startGraceMs ?? 5 * 60_000;
  const maxAttempts = opts.maxStartAttempts ?? 3;
  const result = { released: [] as string[], failed: [] as string[], restarted: [] as string[] };

  for (const t of await deps.store.listByStatus(TaskStatus.WAITING_DEPENDENCIES)) {
    // An earlier cascade in this same run may already have failed it (and settled its dependents).
    if ((await deps.store.getTask(t.task_id))?.status !== TaskStatus.WAITING_DEPENDENCIES) continue;
    const r = await evaluate(deps, t.task_id);
    if (r === 'released') result.released.push(t.task_id);
    if (r === 'failed') {
      result.failed.push(t.task_id);
      await settle(deps, t.task_id);
    }
  }

  const now = deps.clock.now();
  for (const t of await deps.store.listByStatus(TaskStatus.SUBMITTED)) {
    if (!t.released_at || Date.parse(now) - Date.parse(t.released_at) < grace) continue;
    const r = await restartOrFail(deps, t, now, maxAttempts);
    if (r) result[r].push(t.task_id);
  }
  return result;
}

async function restartOrFail(
  deps: Deps, t: TaskRecord, now: string, maxAttempts: number,
): Promise<'restarted' | 'failed' | undefined> {
  const attempts = t.start_attempts ?? 1;
  const claim = { released_at: t.released_at }; // lost if another sweep or the orchestrator moved first
  try {
    if (attempts >= maxAttempts) {
      await transitionTask(deps, t.task_id, TaskStatus.SUBMITTED, TaskStatus.FAILED,
        { error_message: `orchestrator_start_failed:${attempts}_attempts` });
    } else {
      await deps.store.updateTask(t.task_id, TaskStatus.SUBMITTED,
        { released_at: now, start_attempts: attempts + 1, updated_at: now }, claim);
    }
  } catch (err) {
    if (isConditionalCheckFailed(err)) return undefined;
    throw err;
  }
  if (attempts >= maxAttempts) {
    await settle(deps, t.task_id); // its own dependents can never be satisfied now
    return 'failed';
  }
  // Safe if the earlier start was only slow: the orchestrator's first step is the conditional
  // SUBMITTED -> HYDRATING transition (orchestrator.ts transitionTask), so a duplicate no-ops.
  await deps.orchestrator.invoke(t.task_id);
  return 'restarted';
}
