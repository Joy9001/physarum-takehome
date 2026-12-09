import { createHandlers } from '../src/handlers.ts';
import { InMemoryStore } from '../src/store.ts';
import type { TaskPatch } from '../src/store.ts';
import type { TaskRecord } from '../src/types.ts';

export const USER = { user_id: 'u1' };
export const REPO = 'acme/app';

export function makeEnv(opts: { ids?: string[] } = {}) {
  const store = new InMemoryStore();
  const invoked: string[] = [];
  const pushed = new Set<string>();
  const branchChecks: string[] = [];
  const ids = [...(opts.ids ?? ['A', 'B', 'C', 'D', 'E', 'F'])];
  let now = Date.parse('2026-01-01T00:00:00.000Z');
  const ctl = { failInvokes: 0 }; // next N orchestrator invokes throw (start failure)
  const advance = (ms: number) => { now += ms; };
  const deps = {
    store,
    orchestrator: {
      invoke: async (id: string) => {
        invoked.push(id);
        if (ctl.failInvokes > 0) { ctl.failInvokes--; throw new Error('orchestrator invoke failed'); }
      },
    },
    git: {
      branchExists: async (repo: string, branch: string) => {
        branchChecks.push(branch);
        return pushed.has(`${repo}:${branch}`);
      },
    },
    clock: { now: () => new Date(now).toISOString() },
    newId: () => ids.shift() ?? `gen${Math.random()}`,
  };
  const h = createHandlers(deps);

  const task = async (id: string): Promise<TaskRecord> => {
    const t = await store.getTask(id);
    if (!t) throw new Error(`no task ${id}`);
    return t;
  };
  /** Simulate the agent pipeline finishing a task (+ pushing its branch) WITHOUT delivering the stream event. */
  const finishSilently = async (id: string, patch: TaskPatch = {}, o: { push?: boolean } = {}) => {
    await store.updateAttrs(id, {
      status: 'COMPLETED', pr_url: `https://github.com/${REPO}/pull/1`, build_passed: true, ...patch,
    });
    const t = await task(id);
    if (o.push !== false && t.status === 'COMPLETED') pushed.add(`${t.repo}:${t.branch_name}`);
  };
  /** finishSilently + deliver the stream event. */
  const finish = async (id: string, patch: TaskPatch = {}, o: { push?: boolean } = {}) => {
    await finishSilently(id, patch, o);
    await h.onTaskRecordChange(await task(id));
  };
  const create = (req: { depends_on?: string[]; finish_condition?: 'pr_open' | 'checks_green' | 'merged'; repo?: string; user?: string }) =>
    h.createTask({ repo: req.repo ?? REPO, task_description: 'do thing', depends_on: req.depends_on, finish_condition: req.finish_condition },
      { user_id: req.user ?? USER.user_id });
  return { store, h, deps, invoked, pushed, branchChecks, task, finish, finishSilently, create, advance, ctl };
}
