import manifest from '../data/manifest.json';
import fleetRaw from '../data/fleet.json';

export interface Step {
  name: string;
  state: string;
  number: number;
}

export interface Run {
  id: number;
  workflow: string;
  title: string;
  event: string;
  branch: string;
  sha: string;
  status: string;
  conclusion: string | null;
  created: number | null;
  started: number | null;
  updated: number | null;
  seconds: number | null;
  url: string;
  attempt: number;
  steps: Step[];
}

export interface RepoState {
  repo: string;
  private?: boolean;
  default_branch?: string;
  url?: string;
  pushed?: number | null;
  runs: Run[];
  error?: string;
}

export interface FileNode {
  name: string;
  path: string;
  type: 'file';
  kind: string;
  bytes: number;
  mtime?: number;
  thumb?: string;
  thumb_w?: number;
  thumb_h?: number;
}

export interface DirNode {
  name: string;
  path: string;
  type: 'dir';
  children: (DirNode | FileNode)[];
}

export const tree = (manifest as any).tree as DirNode[];
export const manifestGenerated = (manifest as any).generated as string;

export const fleet = {
  generated: (fleetRaw as any).generated as string,
  account: (fleetRaw as any).account as { login: string | null; plan: string | null },
  rateLimitRemaining: (fleetRaw as any).rate_limit_remaining as number | null,
  repos: (((fleetRaw as any).repos as RepoState[]) ?? []).filter((r) => (r.runs?.length ?? 0) > 0),
};

export function countAll(n: DirNode | FileNode): number {
  return n.type === 'file' ? 1 : n.children.reduce((a, c) => a + countAll(c), 0);
}

export function allFiles(node?: DirNode | FileNode, out: FileNode[] = []): FileNode[] {
  if (!node) {
    for (const t of tree) allFiles(t, out);
    return out;
  }
  if (node.type === 'file') {
    out.push(node);
    return out;
  }
  for (const c of node.children) allFiles(c, out);
  return out;
}

export const files = allFiles();

export function encodePath(p: string): string {
  return p.split('/').map(encodeURIComponent).join('/');
}

export function byPath(path: string): DirNode | FileNode | null {
  const parts = path.split('/').filter(Boolean);
  let node: DirNode | FileNode | undefined = tree.find((t) => t.name === parts[0]);
  for (const part of parts.slice(1)) {
    if (!node || node.type !== 'dir') return null;
    node = node.children.find((c) => c.name === part);
  }
  return node ?? null;
}

/** the newest run anywhere, which drives what the viewer shows on the home page */
export function latestRun(): { repo: string; run: Run } | null {
  let best: { repo: string; run: Run } | null = null;
  for (const r of fleet.repos) {
    for (const run of r.runs) {
      if (!best || (run.created ?? 0) > (best.run.created ?? 0)) best = { repo: r.repo, run };
    }
  }
  return best;
}

export function activeRuns(): { repo: string; run: Run }[] {
  const out: { repo: string; run: Run }[] = [];
  for (const r of fleet.repos) {
    for (const run of r.runs) if (run.status !== 'completed') out.push({ repo: r.repo, run });
  }
  return out;
}

/**
 * Files that came out of a given repo's pipeline. The deploy step writes to
 * /data/renders/gate-a/<repo>/ and /data/assets/characters/<repo>/, so the directory
 * name is the reliable link — not a substring match on the whole path.
 */
export function resultsFor(repoName?: string): FileNode[] {
  const visual = files.filter((f) => f.kind === 'image' || f.kind === 'model' || f.kind === 'video');
  if (!repoName) return visual;
  const short = (repoName.split('/')[1] || '').toLowerCase();
  if (!short) return visual;

  const inRepoDir = visual.filter((f) =>
    f.path
      .toLowerCase()
      .split('/')
      .some((seg) => seg === short)
  );
  // fall back to the review renders, which are always the output worth showing
  if (inRepoDir.length) return inRepoDir;
  return visual.filter((f) => f.path.startsWith('renders/'));
}

export function repoFor(path: string): RepoState | undefined {
  // the repo name can appear anywhere in the path: renders/gate-a/NofiForU/... or
  // assets/characters/NofiForU/..., so match any segment, longest name first
  const segs = path.toLowerCase().split('/');
  const sorted = [...fleet.repos].sort(
    (a, b) => (b.repo.split('/')[1] || '').length - (a.repo.split('/')[1] || '').length
  );
  return sorted.find((r) => {
    const short = (r.repo.split('/')[1] || '').toLowerCase();
    return short && segs.includes(short);
  });
}

export function stateOf(run: Run): 'run' | 'pass' | 'fail' | 'idle' {
  if (run.status !== 'completed') return 'run';
  if (run.conclusion === 'success') return 'pass';
  if (!run.conclusion) return 'idle';
  return 'fail';
}

export function humanDuration(s: number | null | undefined): string {
  if (s === null || s === undefined) return '—';
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  if (m < 60) return r ? `${m}m${String(r).padStart(2, '0')}s` : `${m}m`;
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}m`;
}

export function relative(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return '—';
  const d = Math.max(0, now - ts);
  if (d < 60) return `${Math.max(1, Math.round(d))}s ago`;
  if (d < 3600) return `${Math.round(d / 60)}m ago`;
  if (d < 86400) return `${Math.round(d / 3600)}h ago`;
  return `${Math.round(d / 86400)}d ago`;
}

/** the longest run in a set, used to scale the duration bars against each other */
export function maxSeconds(runs: Run[]): number {
  return runs.reduce((a, r) => Math.max(a, r.seconds ?? 0), 1);
}
