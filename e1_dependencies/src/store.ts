import type { DependencyEdge, TaskRecord } from './types.ts';
import type { TaskStatusType } from './task-status.ts';

/** Same `name` the AWS SDK uses, so `isConditionalCheckFailed` matches real errors too. */
export class ConditionalCheckFailedException extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ConditionalCheckFailedException';
  }
}

export class TransactionCanceledException extends Error {
  reasons: string[];
  constructor(reasons: string[]) {
    super(`Transaction cancelled: ${reasons.join(', ')}`);
    this.name = 'TransactionCanceledException';
    this.reasons = reasons;
  }
}

export function isConditionalCheckFailed(err: unknown): boolean {
  return typeof err === 'object' && err !== null && (err as { name?: string }).name === 'ConditionalCheckFailedException';
}

/** TransactWriteItems entries; each Put carries `attribute_not_exists(<pk>)`. */
export type TxItem =
  | { readonly kind: 'put-task'; readonly item: TaskRecord }
  | { readonly kind: 'put-edge'; readonly item: DependencyEdge };

export type TaskPatch = { -readonly [K in keyof TaskRecord]?: TaskRecord[K] | undefined };

/** What the E1 logic needs from DynamoDB (TaskTable + DependencyEdgeTable). */
export interface Store {
  getTask(taskId: string): Promise<TaskRecord | undefined>;
  /** All-or-nothing. Throws TransactionCanceledException if any condition fails. */
  transactWrite(items: readonly TxItem[]): Promise<void>;
  /**
   * UpdateItem with `#status = :expected` (and `#k = :v` for each `expectedAttrs` entry).
   * Throws ConditionalCheckFailedException. `undefined` patch values are omitted.
   */
  updateTask(taskId: string, expectedStatus: TaskStatusType, patch: TaskPatch, expectedAttrs?: TaskPatch): Promise<void>;
  /** Query the StatusIndex GSI (PK status). */
  listByStatus(status: TaskStatusType): Promise<TaskRecord[]>;
  /** UpdateItem with `attribute_exists(task_id)` only (e.g. pr_state from the sweep). */
  updateAttrs(taskId: string, patch: TaskPatch): Promise<void>;
  /** Query PK = predecessor_task_id. Sorted by dependent_task_id (the SK). */
  queryDependents(predecessorTaskId: string): Promise<DependencyEdge[]>;
}

const edgeKey = (e: DependencyEdge) => `${e.predecessor_task_id}\u0000${e.dependent_task_id}`;
const tick = () => Promise.resolve(); // yield, so Promise.all callers really interleave

function applyPatch(rec: TaskRecord, patch: TaskPatch): TaskRecord {
  const next: Record<string, unknown> = { ...rec };
  for (const [k, v] of Object.entries(patch)) if (v !== undefined) next[k] = structuredClone(v);
  return next as unknown as TaskRecord;
}

/**
 * In-memory DynamoDB model. Every operation yields once on entry, then runs its
 * check-and-write with no await in between: that is what makes each call atomic
 * (like a DynamoDB item write) while still letting concurrent callers interleave.
 */
export class InMemoryStore implements Store {
  private tasks = new Map<string, TaskRecord>();
  private edges = new Map<string, DependencyEdge>();
  /** Test seam: runs just before a transaction is evaluated (to inject races). */
  beforeTransact?: () => Promise<void>;

  seedTask(rec: TaskRecord): void {
    this.tasks.set(rec.task_id, structuredClone(rec));
  }
  seedEdge(edge: DependencyEdge): void {
    this.edges.set(edgeKey(edge), structuredClone(edge));
  }
  allEdges(): DependencyEdge[] {
    return [...this.edges.values()];
  }
  allTaskIds(): string[] {
    return [...this.tasks.keys()];
  }

  async getTask(taskId: string): Promise<TaskRecord | undefined> {
    await tick();
    const t = this.tasks.get(taskId);
    return t && structuredClone(t);
  }

  async transactWrite(items: readonly TxItem[]): Promise<void> {
    await this.beforeTransact?.();
    await tick();
    const reasons: string[] = [];
    const seenTasks = new Set<string>();
    const seenEdges = new Set<string>();
    for (const it of items) {
      if (it.kind === 'put-task') {
        const exists = this.tasks.has(it.item.task_id) || seenTasks.has(it.item.task_id);
        seenTasks.add(it.item.task_id);
        reasons.push(exists ? 'ConditionalCheckFailed' : 'None');
      } else {
        const k = edgeKey(it.item);
        const exists = this.edges.has(k) || seenEdges.has(k);
        seenEdges.add(k);
        reasons.push(exists ? 'ConditionalCheckFailed' : 'None');
      }
    }
    if (reasons.some((r) => r !== 'None')) throw new TransactionCanceledException(reasons);
    for (const it of items) {
      if (it.kind === 'put-task') this.tasks.set(it.item.task_id, structuredClone(it.item));
      else this.edges.set(edgeKey(it.item), structuredClone(it.item));
    }
  }

  async updateTask(taskId: string, expectedStatus: TaskStatusType, patch: TaskPatch, expectedAttrs: TaskPatch = {}): Promise<void> {
    await tick();
    const cur = this.tasks.get(taskId);
    if (!cur || cur.status !== expectedStatus) throw new ConditionalCheckFailedException(`status != ${expectedStatus}`);
    for (const [k, v] of Object.entries(expectedAttrs)) {
      if ((cur as unknown as Record<string, unknown>)[k] !== v) throw new ConditionalCheckFailedException(`${k} changed`);
    }
    this.tasks.set(taskId, applyPatch(cur, patch));
  }

  async updateAttrs(taskId: string, patch: TaskPatch): Promise<void> {
    await tick();
    const cur = this.tasks.get(taskId);
    if (!cur) throw new ConditionalCheckFailedException('attribute_exists(task_id)');
    this.tasks.set(taskId, applyPatch(cur, patch));
  }

  async listByStatus(status: TaskStatusType): Promise<TaskRecord[]> {
    await tick();
    return [...this.tasks.values()].filter((t) => t.status === status).map((t) => structuredClone(t));
  }

  async queryDependents(predecessorTaskId: string): Promise<DependencyEdge[]> {
    await tick();
    return [...this.edges.values()]
      .filter((e) => e.predecessor_task_id === predecessorTaskId)
      .sort((a, b) => a.dependent_task_id.localeCompare(b.dependent_task_id))
      .map((e) => structuredClone(e));
  }
}
