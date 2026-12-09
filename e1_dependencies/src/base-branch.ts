// Mirrors abca/cdk/src/handlers/shared/orchestration-base-branch.ts (selectBaseBranch).
export interface PredecessorBranch {
  readonly sub_issue_id: string;
  readonly branch_name: string;
}

export interface BaseBranchSelection {
  readonly base_branch: string;
  readonly merge_branches: readonly string[];
  readonly shape: 'root' | 'linear' | 'diamond';
}

export function selectBaseBranch(params: {
  readonly predecessors: readonly PredecessorBranch[];
  readonly defaultBranch?: string;
}): BaseBranchSelection {
  const defaultBranch = params.defaultBranch ?? 'main';
  const branches = [...new Set(
    params.predecessors.map((p) => p.branch_name).filter((b) => typeof b === 'string' && b.length > 0),
  )].sort();
  if (branches.length === 0) return { base_branch: defaultBranch, merge_branches: [], shape: 'root' };
  if (branches.length === 1) return { base_branch: branches[0]!, merge_branches: [], shape: 'linear' };
  return { base_branch: defaultBranch, merge_branches: branches, shape: 'diamond' };
}
