import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { NaiveScheduler } from '../src/naive.ts';
import type { NaiveTask } from '../src/naive.ts';
import { makeEnv, REPO, USER } from '../../e1_dependencies/support/harness.ts';

// Each check runs one scenario against one implementation and returns violations (empty = passed).
interface Check { naive(): Promise<string[]>; e1(): Promise<string[]> }

/** The check must bite the naive design and pass on E1. */
async function demonstrate(t: TestContext, check: Check) {
  const naive = await check.naive();
  t.diagnostic(`naive violations: ${naive.join(' | ')}`);
  assert.ok(naive.length > 0, 'check did not bite the naive design');
  assert.deepEqual(await check.e1(), []);
}

const count = (xs: string[], x: string) => xs.filter((y) => y === x).length;
const task = (id: string, status: NaiveTask['status'], extra: Partial<NaiveTask> = {}): NaiveTask =>
  ({ id, status, depends_on: [], ...extra });
async function naiveWith(...tasks: NaiveTask[]) {
  const n = new NaiveScheduler();
  for (const t of tasks) await n.put(t);
  return n;
}
const ready = { pr_url: 'https://github.com/acme/app/pull/1', build_passed: true, branch_name: 'bgagent/A/task' };

// ---------------------------------------------------------------- 1. double start

const doubleStart: Check = {
  async naive() {
    const n = await naiveWith(task('A', 'COMPLETED'), task('B', 'PENDING', { depends_on: ['A'] }));
    await Promise.all([n.tick(), n.tick()]); // two overlapping cron runs (slow scan, retry, overlap)
    const k = count(n.invoked, 'B');
    return k === 1 ? [] : [`B invoked ${k} times, expected 1`];
  },
  async e1() {
    const env = makeEnv();
    await env.create({});
    await env.create({ depends_on: ['A'] });
    await env.finishSilently('A');
    const a = await env.task('A');
    // two sweeps plus the stream event delivered twice
    await Promise.all([env.h.sweepStranded(), env.h.sweepStranded(), env.h.onTaskRecordChange(a), env.h.onTaskRecordChange(a)]);
    const k = count(env.invoked, 'B');
    return k === 1 ? [] : [`B invoked ${k} times, expected 1`];
  },
};

// ---------------------------------------------------------------- 2. COMPLETED is not "ready"

const notReady = [
  { name: 'A build failed', patch: { build_passed: false }, error: 'dependency_failed:A:build_failed' },
  { name: 'A has no PR', patch: { pr_url: undefined }, error: 'dependency_failed:A' },
];

const completedIsNotReady: Check = {
  async naive() {
    const v: string[] = [];
    for (const s of notReady) {
      const n = await naiveWith(task('A', 'COMPLETED', { ...ready, ...s.patch }), task('B', 'PENDING', { depends_on: ['A'] }));
      await n.tick();
      if (n.invoked.includes('B')) v.push(`B started although ${s.name}`);
    }
    // merged: PR still open
    const m = await naiveWith(task('A', 'COMPLETED', ready), task('B', 'PENDING', { depends_on: ['A'], finish_condition: 'merged' }));
    await m.tick();
    if (m.invoked.includes('B')) v.push("B started although finish_condition is 'merged' and A's PR is still open");
    // happy path: base branch
    const h = await naiveWith(task('A', 'COMPLETED', ready), task('B', 'PENDING', { depends_on: ['A'] }));
    await h.tick();
    if ((await h.get('B'))?.base_branch !== ready.branch_name) v.push('B started without a base branch from A');
    return v;
  },
  async e1() {
    const v: string[] = [];
    for (const s of notReady) {
      const env = makeEnv();
      await env.create({});
      await env.create({ depends_on: ['A'] });
      await env.finish('A', s.patch);
      const b = await env.task('B');
      if (env.invoked.includes('B')) v.push(`B started although ${s.name}`);
      if (b.status !== 'FAILED' || b.error_message !== s.error) {
        v.push(`${s.name}: expected B FAILED "${s.error}", got ${b.status} "${b.error_message}"`);
      }
    }
    const m = makeEnv();
    await m.create({});
    await m.create({ depends_on: ['A'], finish_condition: 'merged' });
    await m.finish('A'); // PR open, not merged
    if (m.invoked.includes('B') || (await m.task('B')).status !== 'WAITING_DEPENDENCIES') v.push("B not waiting on an open PR under 'merged'");
    const h = makeEnv();
    await h.create({});
    await h.create({ depends_on: ['A'] });
    await h.finish('A');
    const [a, b] = [await h.task('A'), await h.task('B')];
    if (count(h.invoked, 'B') !== 1) v.push('happy path: B not started exactly once');
    if (b.base_branch !== a.branch_name) v.push(`happy path: base_branch ${b.base_branch}, expected ${a.branch_name}`);
    return v;
  },
};

// ---------------------------------------------------------------- 3. failed predecessors, full-table scan

const failedPredecessor: Check = {
  async naive() {
    const n = await naiveWith(task('A', 'FAILED'), task('B', 'PENDING', { depends_on: ['A'] }), task('C', 'PENDING', { depends_on: ['B'] }));
    for (let i = 0; i < 5; i++) await n.tick(); // five "minutes"
    const v: string[] = [];
    for (const id of ['B', 'C']) {
      if ((await n.get(id))?.status === 'PENDING') v.push(`${id} never resolved: still PENDING after 5 ticks, nothing says why`);
    }
    return v;
  },
  async e1() {
    const env = makeEnv();
    for (const deps of [undefined, ['A'], ['B']]) await env.create({ depends_on: deps });
    await env.store.updateAttrs('A', { status: 'FAILED' });
    await env.h.onTaskRecordChange(await env.task('A'));
    const v: string[] = [];
    for (const [id, err] of [['B', 'dependency_failed:A'], ['C', 'dependency_failed:B']]) {
      const t = await env.task(id!);
      if (t.status !== 'FAILED' || t.error_message !== err) v.push(`${id}: expected FAILED "${err}", got ${t.status} "${t.error_message}"`);
    }
    return v;
  },
};

const N = 1000; // unrelated finished tasks already in the table
const MAX_READS = 50; // naive is allowed no more than this per tick; E1 gets a much tighter budget below
const E1_MAX_READS = 20;

const scanScale: Check = {
  async naive() {
    const n = await naiveWith(task('A', 'RUNNING'), task('B', 'PENDING', { depends_on: ['A'] }));
    for (let i = 0; i < N; i++) await n.put(task(`X${i}`, 'COMPLETED'));
    const v: string[] = [];
    n.reads = 0;
    await n.tick(); // idle: nothing to start
    if (n.reads > MAX_READS) v.push(`idle tick read ${n.reads} rows`);
    await n.setStatus('A', 'COMPLETED');
    n.reads = 0;
    await n.tick(); // releases B
    if (!n.invoked.includes('B')) v.push('B was not released');
    if (n.reads > MAX_READS) v.push(`releasing B read ${n.reads} rows (table has ${N + 2})`);
    return v;
  },
  async e1() {
    const env = makeEnv();
    await env.create({});
    await env.create({ depends_on: ['A'] });
    for (let i = 0; i < N; i++) {
      env.store.seedTask({
        task_id: `X${i}`, user_id: USER.user_id, repo: REPO, status: 'COMPLETED',
        branch_name: `bgagent/X${i}/task`, created_at: '2026-01-01T00:00:00.000Z', updated_at: '2026-01-01T00:00:00.000Z',
      });
    }
    await env.finishSilently('A');
    const a = await env.task('A');
    // Count rows returned by every read the stream consumer makes (the primary path; the sweep is a backstop).
    const s = env.store;
    let reads = 0;
    const [get, deps, byStatus] = [s.getTask.bind(s), s.queryDependents.bind(s), s.listByStatus.bind(s)];
    s.getTask = async (id) => { const r = await get(id); reads += r ? 1 : 0; return r; };
    s.queryDependents = async (id) => { const r = await deps(id); reads += r.length; return r; };
    s.listByStatus = async (st) => { const r = await byStatus(st); reads += r.length; return r; };
    await env.h.onTaskRecordChange(a);
    const v: string[] = [];
    if (!env.invoked.includes('B')) v.push('B was not released');
    if (reads > E1_MAX_READS) v.push(`releasing B read ${reads} rows`);
    return v;
  },
};

test('double-start: naive starts B twice, E1 once', (t) => demonstrate(t, doubleStart));
test('COMPLETED is not ready: naive starts B on failed build / no PR / open PR and gives no base branch, E1 does not', (t) => demonstrate(t, completedIsNotReady));
test('failed predecessor: naive leaves B and C PENDING forever, E1 fails both with a reason', (t) => demonstrate(t, failedPredecessor));
test('scale: naive reads the whole table every tick, E1 reads O(1) rows per release', (t) => demonstrate(t, scanScale));
