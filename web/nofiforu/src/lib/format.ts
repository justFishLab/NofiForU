export function fileSize(bytes: number): string {
  if (!bytes && bytes !== 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1048576).toFixed(1)} MB`;
  return `${(bytes / 1073741824).toFixed(2)} GB`;
}

export function kindLabel(kind: string): string {
  switch (kind) {
    case 'model': return 'glb';
    case 'video': return 'video';
    case 'data': return 'json';
    case 'html': return 'html';
    default: return '';
  }
}
