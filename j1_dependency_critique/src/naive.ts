// Deliberate reproduction of the AI tool's design: a depends_on list + a cron that starts any task whose deps are COMPLETED. Do not fix.
export interface NaiveTask {
  id: string;
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED';
  depends_on: string[];
  // The design ignores everything below; they exist so scenarios can describe the real world.
  branch_name?: string;
  pr_url?: string;
  build_passed?: boolean;
  finish_condition?: string;
  base_branch?: string;
}

const tick = () => Promise.resolve(); // yield on every table op, like E1's InMemoryStore, so overlapping scans interleave

export class NaiveScheduler {
  private table = new Map<string, NaiveTask>();
  readonly invoked: string[] = [];
  /** Rows returned by scan/get since construction. */
  reads = 0;
  readonly orchestrator = { invoke: async (id: string) => { this.invoked.push(id); } };

  async put(task: NaiveTask): Promise<void> {
    await tick();
    this.table.set(task.id, structuredClone(task));
  }
  async get(id: string): Promise<NaiveTask | undefined> {
    await tick();
    const t = this.table.get(id);
    if (t) this.reads++;
    return t && structuredClone(t);
  }
  async scan(): Promise<NaiveTask[]> {
    await tick();
    const rows = [...this.table.values()].map((t) => structuredClone(t));
    this.reads += rows.length;
    return rows;
  }
  /** Unconditional write: no "status must still be PENDING" condition. */
  async setStatus(id: string, status: NaiveTask['status']): Promise<void> {
    await tick();
    const t = this.table.get(id);
    if (t) t.status = status;
  }

  /** The every-minute cron. */
  async tick(): Promise<void> {
    const all = await this.scan();
    const byId = new Map(all.map((t) => [t.id, t]));
    for (const t of all) {
      if (t.status !== 'PENDING') continue;
      if (!t.depends_on.every((d) => byId.get(d)?.status === 'COMPLETED')) continue;
      await this.setStatus(t.id, 'RUNNING');
      await this.orchestrator.invoke(t.id);
    }
  }
}
