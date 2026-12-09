import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeEnv } from '../support/harness.ts';

const MIN = 60_000;
const count = (xs: string[], x: string) => xs.filter((y) => y === x).length;

test('sweep releases a WAITING task whose predecessor finished but whose stream event was lost', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.finishSilently('A'); // no onTaskRecordChange
  assert.equal((await env.task('B')).status, 'WAITING_DEPENDENCIES');

  const r = await env.h.sweepStranded();
  assert.deepEqual(r.released, ['B']);
  assert.equal((await env.task('B')).status, 'SUBMITTED');
  assert.equal((await env.task('B')).base_branch, (await env.task('A')).branch_name);
  assert.equal(count(env.invoked, 'B'), 1);
});

test('sweep fails a WAITING task whose predecessor timed out, and cascades', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  await env.store.updateAttrs('A', { status: 'TIMED_OUT' }); // lost event
  const r = await env.h.sweepStranded();
  assert.deepEqual(r.failed, ['B']);
  assert.equal((await env.task('B')).error_message, 'dependency_failed:A');
  assert.equal((await env.task('C')).status, 'FAILED');
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
});

test('sweep leaves still-pending WAITING tasks alone', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  const r = await env.h.sweepStranded();
  assert.deepEqual(r, { released: [], failed: [], restarted: [] });
  assert.equal((await env.task('B')).status, 'WAITING_DEPENDENCIES');
});

test('released task whose orchestrator start failed is restarted after the grace period, not before', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  env.ctl.failInvokes = 1;
  await assert.rejects(env.finish('A'), /orchestrator invoke failed/);
  assert.equal((await env.task('B')).status, 'SUBMITTED'); // claimed, but never started

  env.advance(2 * MIN);
  assert.deepEqual((await env.h.sweepStranded()).restarted, []); // inside grace
  env.advance(4 * MIN);
  assert.deepEqual((await env.h.sweepStranded()).restarted, ['B']);
  assert.equal(count(env.invoked, 'B'), 2);
  assert.equal((await env.task('B')).start_attempts, 2);
});

test('concurrent sweeps restart a stranded task exactly once', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  env.ctl.failInvokes = 1;
  await assert.rejects(env.finish('A'));
  env.advance(6 * MIN);
  await Promise.all([env.h.sweepStranded(), env.h.sweepStranded(), env.h.sweepStranded()]);
  assert.equal(count(env.invoked, 'B'), 2); // the failed release + exactly one restart
});

test('after maxStartAttempts the task FAILS and its dependents cascade', async () => {
  const env = makeEnv();
  await env.create({});
  await env.create({ depends_on: ['A'] });
  await env.create({ depends_on: ['B'] });
  env.ctl.failInvokes = 10;
  await assert.rejects(env.finish('A'));
  for (let i = 0; i < 3; i++) {
    env.advance(6 * MIN);
    await env.h.sweepStranded({ maxStartAttempts: 3 }).catch(() => undefined); // restart invokes throw too
  }
  const b = await env.task('B');
  assert.equal(b.status, 'FAILED');
  assert.equal(b.error_message, 'orchestrator_start_failed:3_attempts');
  assert.equal(count(env.invoked, 'B'), 3);
  assert.equal((await env.task('C')).error_message, 'dependency_failed:B');
});

test('sweep ignores root SUBMITTED tasks and tasks the orchestrator already moved on', async () => {
  const env = makeEnv();
  await env.create({}); // root: no released_at, ABCA's reconcile-stranded-tasks owns it
  await env.create({ depends_on: ['A'] });
  await env.finish('A');
  await env.store.updateAttrs('B', { status: 'HYDRATING' });
  env.advance(60 * MIN);
  await env.store.updateAttrs('A', { status: 'SUBMITTED' });
  assert.deepEqual(await env.h.sweepStranded(), { released: [], failed: [], restarted: [] });
});
