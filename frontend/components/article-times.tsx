import { formatDisplayDate } from '../lib/cluster-helpers';
import type { ClusterSummary } from '../lib/types';

export function ArticleTimes({
  cluster,
  compact = false,
}: {
  cluster: ClusterSummary;
  compact?: boolean;
}) {
  const published = validDate(cluster.publishedAt);
  const collected = validDate(cluster.createdAt);
  return (
    <span className="inline-flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
      {published ? (
        <time dateTime={published}>{!compact && '公開 '}{formatDisplayDate(published)}</time>
      ) : (
        !compact && <span>公開日時不明</span>
      )}
      {(!compact || !published) && collected && (
        <time dateTime={collected}>取得 {formatDisplayDate(collected)}</time>
      )}
    </span>
  );
}

function validDate(value?: string) {
  return value && Number.isFinite(Date.parse(value)) ? value : undefined;
}
