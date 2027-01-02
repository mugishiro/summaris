import type { ClusterSummary } from './types';

export type SourceGroup = {
  id: string;
  label: string;
  url?: string;
  clusters: ClusterSummary[];
};

export function deriveDisplayTitle(cluster: ClusterSummary): string {
  return cluster.headlineJa?.trim() || cluster.headline.trim();
}

export function formatDisplayDate(timestamp?: string): string {
  if (!timestamp) {
    return '';
  }
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return timestamp;
  }
  return date.toLocaleString('ja-JP', { hour12: false });
}

export function toTimestamp(value?: string): number {
  if (!value) {
    return 0;
  }
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}

export function getRegistrationTimestamp(cluster: ClusterSummary): number {
  return toTimestamp(cluster.createdAt) || toTimestamp(cluster.publishedAt);
}

// Several items can arrive in one second. Keep their order stable on reload.
export function compareByAcquisition(a: ClusterSummary, b: ClusterSummary): number {
  const delta = getRegistrationTimestamp(b) - getRegistrationTimestamp(a);
  return delta || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
}

export function groupClustersBySource(clusters: ClusterSummary[]): SourceGroup[] {
  const groups = new Map<string, SourceGroup>();
  for (const cluster of clusters) {
    for (const source of cluster.sources) {
      const id = source.id || 'unknown';
      let group = groups.get(id);
      if (!group) {
        group = { id, label: source.name?.trim() || id, clusters: [] };
        groups.set(id, group);
      }
      group.url ||= source.siteUrl || source.articleUrl || source.url;
      group.clusters.push(cluster);
    }
  }
  return [...groups.values()].sort((a, b) => a.label.localeCompare(b.label, 'ja'));
}

// Older rows sometimes stored a JSON response or Markdown section in summaryLong.
function summaryText(raw: string): string {
  let text = raw.trim();
  const section = text.match(/\*\*summary_long\*\*\s*:\s*([\s\S]*?)(?=\*\*[a-z_]+\*\*\s*:|$)/i);
  if (section) text = section[1].trim();
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start >= 0 && end > start) {
    try {
      const data = JSON.parse(text.slice(start, end + 1));
      for (const value of [data.summary_long, data.summaryLong, data.summary]) {
        if (typeof value === 'string' && value.trim()) {
          text = value.trim();
          break;
        }
      }
    } catch {
      // Braces in plain text are valid.
    }
  }
  text = text.replace(
    /^Here\s+(?:is|are)\s+the\s+(?:summarized\s+article|summary|summaries|diff\s+points).*?:\s*/i,
    ''
  );
  const japanese = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]/.test(line));
  return japanese.length ? japanese.join('\n') : text;
}

export function normaliseClusterSummary(cluster: ClusterSummary): ClusterSummary {
  const status = cluster.detailStatus ?? 'partial';
  if (status !== 'ready' && status !== 'stale') {
    return {
      ...cluster,
      detailStatus: cluster.detailFailureReason?.trim() ? 'failed' : status,
      summaryLong: ''
    };
  }
  const summaryLong = summaryText(cluster.summaryLong ?? '');
  if (
    !summaryLong ||
    summaryLong.includes('要約を生成できませんでした') ||
    summaryLong.includes('要約は生成されていません')
  ) {
    return { ...cluster, detailStatus: 'failed', summaryLong: '' };
  }
  return { ...cluster, summaryLong };
}
