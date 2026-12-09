import type { TaskStatusType } from './task-status.ts';

/** When a predecessor counts as "finished" for its dependent. */
export type FinishCondition = 'pr_open' | 'checks_green' | 'merged';
export const FINISH_CONDITIONS: readonly FinishCondition[] = ['pr_open', 'checks_green', 'merged'];
export const DEFAULT_FINISH_CONDITION: FinishCondition = 'checks_green';

/** Subset of ABCA's TaskRecord (shared/types.ts:159) plus the E1 fields. */
export interface TaskRecord {
  readonly task_id: string;
  readonly user_id: string;
  readonly repo: string;
  readonly status: TaskStatusType;
  readonly task_description?: string;
  readonly branch_name: string;
  readonly pr_url?: string;
  readonly build_passed?: boolean;
  /** Written by the PR-outcome sweep (sweep-pr-outcomes.ts). */
  readonly pr_state?: 'open' | 'merged' | 'closed' | 'not_found';
  readonly pr_closed_at?: string;
  // --- E1 ---
  /** Predecessor task ids. Immutable after create. */
  readonly depends_on?: readonly string[];
  readonly finish_condition?: FinishCondition;
  /** Set at release; undefined means "repo default branch" (always so for `merged`). */
  readonly base_branch?: string;
  /** Diamond only: predecessor branches the agent merges into the work branch. */
  readonly merge_branches?: readonly string[];
  readonly error_message?: string;
  readonly released_at?: string;
  /** Orchestrator start attempts since release (the stranded sweep re-invokes up to a cap). */
  readonly start_attempts?: number;
  readonly created_at: string;
  readonly updated_at: string;
}

/** Reverse-edge row: PK predecessor_task_id, SK dependent_task_id. */
export interface DependencyEdge {
  readonly predecessor_task_id: string;
  readonly dependent_task_id: string;
  readonly user_id: string;
}

export interface CreateTaskRequest {
  readonly repo: string;
  readonly task_description?: string;
  readonly depends_on?: readonly string[];
  /** Per dependent task; default `checks_green`. */
  readonly finish_condition?: FinishCondition;
}

export interface UserContext {
  readonly user_id: string;
}
