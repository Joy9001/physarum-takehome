import assert from 'node:assert/strict';
import { test } from 'node:test';
import { selectBaseBranch } from '../src/base-branch.ts';
import { DependencyError, MAX_DEPENDS_ON, NO_BUILD_CHECK_DETAIL, transitionTask } from '../src/dependencies.ts';
import { TaskStatus, VALID_TRANSITIONS } from '../src/task-status.ts';
import { makeEnv, REPO } from '../support/harness.ts';

const count = (xs: string[], x: string) => xs.filter((y) => y === x).length;
const rejects = (p: Promise<unknown>, code: string) =>
  assert.rejects(p, (e: unknown) => e instanceof DependencyError && e.code === code);

test('status table: WAITING_DEPENDENCIES -> SUBMITTED | FAILED | CANCELLED only', async () => {
  assert.deepEqual([...VALID_TRANSITIONS.WAITING_DEPENDENCIES], ['SUBMITTED', 'FAILED', 'CANCELLED']);
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await assert.rejects(transitionTask(env.deps, 'B', TaskStatus.WAITING_DEPENDENCIES, TaskStatus.RUNNING), /Invalid transition/);
});

test('root task is SUBMITTED and invoked immediately; waiting task is not invoked', async () => {
  const env = makeEnv();
  assert.equal((await env.create({})).status, 'SUBMITTED');
  assert.equal((await env.create({ depends_on: ['A'] })).status, 'WAITING_DEPENDENCIES');
  assert.deepEqual(env.invoked, ['A']);
});

test('happy path chain A->B->C: each starts from its predecessor branch', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  await env.finish('A');
  const b = await env.task('B');
  assert.equal(b.status, 'SUBMITTED');
  assert.equal(b.base_branch, (await env.task('A')).branch_name);
  assert.equal(b.merge_branches, undefined);
  assert.equal((await env.task('C')).status, 'WAITING_DEPENDENCIES');
  assert.deepEqual(env.invoked, ['A', 'B']);

  await env.finish('B');
  const c = await env.task('C');
  assert.equal(c.status, 'SUBMITTED');
  assert.equal(c.base_branch, b.branch_name);
  assert.deepEqual(env.invoked, ['A', 'B', 'C']);
});

test('non-terminal stream images are ignored', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.store.updateAttrs('A', { status: 'RUNNING' });
  await env.h.onTaskRecordChange(await env.task('A'));
  await env.h.onTaskRecordChange(undefined);
  assert.equal((await env.task('B')).status, 'WAITING_DEPENDENCIES');
});

test('default checks_green: build_passed=false fails dependent and cascades multi-level', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  await env.create({ depends_on: ['C'] });
  await env.finish('A', { build_passed: false });
  const [b, c, d] = [await env.task('B'), await env.task('C'), await env.task('D')];
  assert.equal(b.status, 'FAILED');
  assert.equal(b.error_message, 'dependency_failed:A:build_failed');
  assert.equal(c.error_message, 'dependency_failed:B');
  assert.equal(d.error_message, 'dependency_failed:C');
  assert.deepEqual(env.invoked, ['A']);
});

test('checks_green is strict: no build result fails with an explicit no_build_check_ran reason', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.finish('A', { build_passed: undefined });
  const b = await env.task('B');
  assert.equal(b.status, 'FAILED');
  assert.equal(b.error_message, `dependency_failed:A:${NO_BUILD_CHECK_DETAIL}`);
  assert.match(b.error_message ?? '', /no_build_check_ran.*pr_open/);
});

test('checks_green fails when the predecessor opened no PR', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.finish('A', { pr_url: undefined });
  assert.equal((await env.task('B')).error_message, 'dependency_failed:A');
});

test('pr_open is the escape hatch for repos without a build step', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'], finish_condition: 'pr_open' });
  await env.finish('A', { build_passed: undefined });
  assert.equal((await env.task('B')).status, 'SUBMITTED');
});

test('pr_open: released on COMPLETED + pr_url even when build failed; fails without PR', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({});
  await env.create({ depends_on: ['A'], finish_condition: 'pr_open' });
  await env.create({ depends_on: ['B'], finish_condition: 'pr_open' });
  await env.finish('A', { build_passed: false });
  assert.equal((await env.task('C')).status, 'SUBMITTED');
  await env.finish('B', { pr_url: undefined });
  assert.equal((await env.task('D')).error_message, 'dependency_failed:B');
});

test('merged: waits for merge, then starts from default branch (no base, no merge list, no branch check)', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'], finish_condition: 'merged' });
  await env.finish('A', {}, { push: false });
  assert.equal((await env.task('B')).status, 'WAITING_DEPENDENCIES');
  await env.h.onPrOutcome('A', 'merged');
  const b = await env.task('B');
  assert.equal(b.status, 'SUBMITTED');
  assert.equal(b.base_branch, undefined);
  assert.equal(b.merge_branches, undefined);
  assert.equal(env.branchChecks.length, 0);
  assert.deepEqual(env.invoked, ['A', 'B']);
});

test('merged: PR closed unmerged fails the dependent and cascades', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'], finish_condition: 'merged' });
  await env.create({ depends_on: ['B'] });
  await env.finish('A');
  await env.h.onPrOutcome('A', 'closed');
  assert.equal((await env.task('B')).error_message, 'dependency_failed:A:pr_closed');
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
});

test('duplicate and concurrent stream deliveries invoke the orchestrator exactly once', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.finishSilently('A');
  const img = await env.task('A');
  await env.h.onTaskRecordChange(img);
  await env.h.onTaskRecordChange(img);
  assert.equal(count(env.invoked, 'B'), 1);

  const env2 = makeEnv();
  await env2.create({});
  await env2.create({ depends_on: ['A'] });
  await env2.finishSilently('A');
  const img2 = await env2.task('A');
  await Promise.all(Array.from({ length: 8 }, () => env2.h.onTaskRecordChange(img2)));
  assert.equal(count(env2.invoked, 'B'), 1);
  assert.equal((await env2.task('B')).status, 'SUBMITTED');
});

test('concurrent onPrOutcome deliveries release a merged dependent once', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'], finish_condition: 'merged' });
  await env.finish('A');
  await Promise.all([1, 2, 3].map(() => env.h.onPrOutcome('A', 'merged')));
  assert.equal(count(env.invoked, 'B'), 1);
});

test('branch never pushed: dependent FAILED (predecessor_branch_missing), never falls back to main', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  await env.finish('A', {}, { push: false });
  const b = await env.task('B');
  assert.equal(b.status, 'FAILED');
  assert.equal(b.error_message, 'predecessor_branch_missing:A');
  assert.equal(b.base_branch, undefined);
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
  assert.deepEqual(env.invoked, ['A']);
});

test('cycle rejected (seeded cyclic store); self, duplicate and too-many rejected', async () => {
  const env = makeEnv({ ids: ['C', 'S', 'D', 'T'] });
  const base = { user_id: 'u1', repo: REPO, status: TaskStatus.WAITING_DEPENDENCIES, branch_name: 'b', created_at: 'x', updated_at: 'x' } as const;
  env.store.seedTask({ ...base, task_id: 'X', depends_on: ['Y'] });
  env.store.seedTask({ ...base, task_id: 'Y', depends_on: ['X'] });
  await rejects(env.create({ depends_on: ['X'] }), 'dependency_cycle');
  assert.equal(await env.store.getTask('C'), undefined);

  await rejects(env.create({ depends_on: ['S'] }), 'self_dependency');
  await rejects(env.create({ depends_on: ['X', 'X'] }), 'duplicate_dependency');
  const many = Array.from({ length: MAX_DEPENDS_ON + 1 }, (_, i) => `P${i}`);
  await rejects(env.create({ depends_on: many }), 'too_many_dependencies');
  await rejects(env.create({ depends_on: ['X'], finish_condition: 'nope' as never }), 'invalid_finish_condition');
});

test('other-user predecessor yields the same error as a nonexistent one', async () => {
  const env = makeEnv({ ids: ['A', 'B1', 'B2'] });
  await env.create({ user: 'victim' });
  const err = async (id: string) => {
    try {
      await env.create({ depends_on: [id], user: 'attacker' });
    } catch (e) {
      return e as DependencyError;
    }
    throw new Error('expected rejection');
  };
  const other = await err('A');
  const missing = await err('does-not-exist');
  assert.equal(other.code, 'dependency_not_found');
  assert.equal(other.code, missing.code);
  assert.equal(other.message, missing.message);
  assert.deepEqual(env.store.allTaskIds(), ['A']);
});

test('predecessor in a different repo is rejected', async () => {
  const env = makeEnv();
  await env.create({});
  await rejects(env.create({ depends_on: ['A'], repo: 'acme/other' }), 'dependency_repo_mismatch');
  assert.deepEqual(env.store.allTaskIds(), ['A']);
});

test('predecessor already finished at create: released immediately', async () => {
  const env = makeEnv();
  await env.create({});
  await env.finish('A');
  const r = await env.create({ depends_on: ['A'] });
  assert.equal(r.status, 'SUBMITTED');
  assert.equal((await env.task('B')).base_branch, (await env.task('A')).branch_name);
  assert.deepEqual(env.invoked, ['A', 'B']);
});

test('predecessor already failed at create: dependent is created FAILED', async () => {
  const env = makeEnv();
  await env.create({});
  await env.store.updateAttrs('A', { status: 'FAILED' });
  assert.equal((await env.create({ depends_on: ['A'] })).status, 'FAILED');
  assert.deepEqual(env.invoked, ['A']);
});

test('race: predecessor finishes between validation and write -> exactly one release', async () => {
  // (a) finish + event delivered before the edges exist (event finds no dependents)
  const a = makeEnv();
  await a.create({});
  a.store.beforeTransact = async () => {
    a.store.beforeTransact = undefined;
    await a.finish('A');
  };
  assert.equal((await a.create({ depends_on: ['A'] })).status, 'SUBMITTED');
  assert.equal(count(a.invoked, 'B'), 1);

  // (b) finish before the write, event delivered concurrently with the create
  const b = makeEnv();
  await b.create({});
  b.store.beforeTransact = async () => {
    b.store.beforeTransact = undefined;
    await b.finishSilently('A');
  };
  const created = b.create({ depends_on: ['A'] });
  // duplicate terminal images delivered while the create is in flight (store is re-read, image is not trusted)
  const events = Promise.all([1, 2, 3].map(() => b.h.onTaskRecordChange({ task_id: 'A', status: 'COMPLETED' })));
  await Promise.all([created, events]);
  await b.h.onTaskRecordChange({ task_id: 'A', status: 'COMPLETED' });
  assert.equal(count(b.invoked, 'B'), 1);
  assert.equal((await b.task('B')).status, 'SUBMITTED');
});

test('cascade is idempotent and recovers a partially applied cascade on redelivery', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  // Simulate a crash: B already FAILED but C was never cascaded.
  await env.store.updateAttrs('A', { status: 'FAILED' });
  await env.store.updateAttrs('B', { status: 'FAILED', error_message: 'dependency_failed:A' });
  await env.h.onTaskRecordChange(await env.task('A'));
  await env.h.onTaskRecordChange(await env.task('A'));
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
});

test('user-cancelled WAITING dependent cascades to its own dependents', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  await env.store.updateTask('B', 'WAITING_DEPENDENCIES', { status: 'CANCELLED' });
  await env.h.onTaskRecordChange(await env.task('B'));
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
  await env.finish('A'); // A's late completion must not resurrect B
  assert.equal((await env.task('B')).status, 'CANCELLED');
  assert.equal(count(env.invoked, 'B'), 0);
});

test('diamond (2 preds): waits for both, then default branch + merge_branches', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({});
  await env.create({ depends_on: ['A', 'B'] });
  await env.finish('A');
  assert.equal((await env.task('C')).status, 'WAITING_DEPENDENCIES');
  await env.finish('B');
  const c = await env.task('C');
  assert.equal(c.status, 'SUBMITTED');
  assert.equal(c.base_branch, 'main');
  assert.deepEqual(c.merge_branches, [(await env.task('A')).branch_name, (await env.task('B')).branch_name].sort());
  assert.equal(count(env.invoked, 'C'), 1);
  assert.equal(selectBaseBranch({ predecessors: [] }).shape, 'root');
});

test('diamond: one failed predecessor fails the dependent without waiting for the other', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({});
  await env.create({ depends_on: ['A', 'B'] });
  await env.finish('A', { build_passed: false });
  assert.equal((await env.task('C')).error_message, 'dependency_failed:A:build_failed');
});

test('transaction atomicity: an edge write failure leaves no task and no edges', async () => {
  const env = makeEnv({ ids: ['A', 'B', 'C'] });
  await env.create({});
  await env.create({});
  env.store.seedEdge({ predecessor_task_id: 'B', dependent_task_id: 'C', user_id: 'u1' }); // collides with 2nd edge
  await assert.rejects(env.create({ depends_on: ['A', 'B'] }), { name: 'TransactionCanceledException' });
  assert.equal(await env.store.getTask('C'), undefined);
  assert.deepEqual(env.store.allEdges().map((e) => `${e.predecessor_task_id}>${e.dependent_task_id}`), ['B>C']);
});
