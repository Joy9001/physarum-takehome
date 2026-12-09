import { createTask, settle } from './dependencies.ts';
import type { Deps } from './dependencies.ts';
import { isConditionalCheckFailed } from './store.ts';
import { sweepStranded } from './sweep.ts';
import type { SweepOptions } from './sweep.ts';
import { TERMINAL_STATUSES } from './task-status.ts';
import type { CreateTaskRequest, TaskRecord, UserContext } from './types.ts';

export function createHandlers(deps: Deps) {
  return {
    /** POST /tasks */
    createTask: (req: CreateTaskRequest, user: UserContext) => createTask(deps, req, user),

    /**
     * TaskTable stream consumer (one record's NEW_IMAGE, already unmarshalled).
     * Non-terminal images are ignored. The store is re-read for truth, so a stale
     * or duplicate image is harmless.
     */
    async onTaskRecordChange(newImage: Partial<TaskRecord> | undefined): Promise<void> {
      if (!newImage?.task_id || !newImage.status || !TERMINAL_STATUSES.includes(newImage.status)) return;
      await settle(deps, newImage.task_id);
    },

    /** Event `pr_outcome_recorded` from the PR-outcome sweep. */
    async onPrOutcome(taskId: string, outcome: 'merged' | 'closed'): Promise<void> {
      try {
        await deps.store.updateAttrs(taskId, { pr_state: outcome, pr_closed_at: deps.clock.now() });
      } catch (err) {
        if (isConditionalCheckFailed(err)) return; // task gone
        throw err;
      }
      await settle(deps, taskId);
    },

    /** Scheduled (e.g. every 5 min) stranded-task sweep. */
    sweepStranded: (opts?: SweepOptions) => sweepStranded(deps, opts),
  };
}
