import manifest from '../data/manifest.json';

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
  thumb_bytes?: number;
}
export interface DirNode {
  name: string;
  path: string;
  type: 'dir';
  children: (DirNode | FileNode)[];
}

export const tree = (manifest as any).tree as DirNode[];
export const generated = (manifest as any).generated as string;

export function countAll(n: DirNode | FileNode): number {
  if (n.type === 'file') return 1;
  return n.children.reduce((a, c) => a + countAll(c), 0);
}

export function encodePath(p: string): string {
  return p.split('/').map(encodeURIComponent).join('/');
}

export function byPath(path: string): FileNode | DirNode | null {
  const parts = path.split('/').filter(Boolean);
  let node: DirNode | FileNode | undefined = tree.find((t) => t.name === parts[0]);
  for (const part of parts.slice(1)) {
    if (!node || node.type !== 'dir') return null;
    node = node.children.find((c) => c.name === part) as DirNode | FileNode | undefined;
  }
  return node ?? null;
}

/** flat list of files, optionally filtered by kind */
export function allFiles(node: DirNode | FileNode = { name: '', path: '', type: 'dir', children: tree } as DirNode, out: FileNode[] = []): FileNode[] {
  if (node.type === 'file') { out.push(node); return out; }
  for (const c of node.children) allFiles(c, out);
  return out;
}

export const files = allFiles();
