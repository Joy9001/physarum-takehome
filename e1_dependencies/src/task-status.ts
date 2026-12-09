// Mirrors abca/cdk/src/constructs/task-status.ts, plus WAITING_DEPENDENCIES (E1).
export const TaskStatus = {
  PENDING_UPLOADS: 'PENDING_UPLOADS',
  WAITING_DEPENDENCIES: 'WAITING_DEPENDENCIES',
  QUEUED: 'QUEUED',
  SUBMITTED: 'SUBMITTED',
  HYDRATING: 'HYDRATING',
  RUNNING: 'RUNNING',
  AWAITING_APPROVAL: 'AWAITING_APPROVAL',
  FINALIZING: 'FINALIZING',
  COMPLETED: 'COMPLETED',
  FAILED: 'FAILED',
  CANCELLED: 'CANCELLED',
  TIMED_OUT: 'TIMED_OUT',
} as const;

export type TaskStatusType = typeof TaskStatus[keyof typeof TaskStatus];

export const TERMINAL_STATUSES: readonly TaskStatusType[] = [
  TaskStatus.COMPLETED,
  TaskStatus.FAILED,
  TaskStatus.CANCELLED,
  TaskStatus.TIMED_OUT,
];

/** Pre-active: no compute, no concurrency slot (like PENDING_UPLOADS / QUEUED). */
export const PRE_ACTIVE_STATUSES: readonly TaskStatusType[] = [
  TaskStatus.PENDING_UPLOADS,
  TaskStatus.WAITING_DEPENDENCIES,
  TaskStatus.QUEUED,
];

export const ACTIVE_STATUSES: readonly TaskStatusType[] = [
  TaskStatus.SUBMITTED,
  TaskStatus.HYDRATING,
  TaskStatus.RUNNING,
  TaskStatus.AWAITING_APPROVAL,
  TaskStatus.FINALIZING,
];

export const VALID_TRANSITIONS: Readonly<Record<TaskStatusType, readonly TaskStatusType[]>> = {
  [TaskStatus.PENDING_UPLOADS]: [TaskStatus.SUBMITTED, TaskStatus.FAILED, TaskStatus.CANCELLED],
  // E1: released -> SUBMITTED; dependency/branch failure -> FAILED; user cancel -> CANCELLED.
  [TaskStatus.WAITING_DEPENDENCIES]: [TaskStatus.SUBMITTED, TaskStatus.FAILED, TaskStatus.CANCELLED],
  [TaskStatus.QUEUED]: [TaskStatus.SUBMITTED, TaskStatus.CANCELLED, TaskStatus.FAILED],
  [TaskStatus.SUBMITTED]: [TaskStatus.QUEUED, TaskStatus.HYDRATING, TaskStatus.FAILED, TaskStatus.CANCELLED],
  [TaskStatus.HYDRATING]: [TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL, TaskStatus.FAILED, TaskStatus.CANCELLED],
  [TaskStatus.RUNNING]: [
    TaskStatus.AWAITING_APPROVAL,
    TaskStatus.FINALIZING,
    TaskStatus.CANCELLED,
    TaskStatus.TIMED_OUT,
    TaskStatus.FAILED,
  ],
  [TaskStatus.AWAITING_APPROVAL]: [TaskStatus.RUNNING, TaskStatus.CANCELLED, TaskStatus.FAILED],
  [TaskStatus.FINALIZING]: [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.TIMED_OUT],
  [TaskStatus.COMPLETED]: [],
  [TaskStatus.FAILED]: [],
  [TaskStatus.CANCELLED]: [],
  [TaskStatus.TIMED_OUT]: [],
};
