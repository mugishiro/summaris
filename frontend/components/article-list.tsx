import { deriveDisplayTitle, groupClustersBySource } from '../lib/cluster-helpers';
import type { ClusterSummary } from '../lib/types';
import { ArticleTimes } from './article-times';
import { DetailStatusBadge } from './detail-status-badge';

type ListProps = {
  articles: ClusterSummary[];
  onOpen: (id: string) => void;
  showSource?: boolean;
};

export function ArticleList({ articles, onOpen, showSource }: ListProps) {
  return (
    <ul className="max-h-[60vh] overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800">
      {articles.map((cluster) => {
        return (
          <li key={cluster.id}>
            <button
              type="button"
              onClick={() => onOpen(cluster.id)}
              className="flex w-full items-start gap-3 px-4 py-3 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800/60"
            >
              <span className="min-w-0 flex-1">
                <ArticleTimes cluster={cluster} compact />
                {showSource && (
                  <span className="text-xs text-slate-500"> ・ {cluster.sources[0]?.name}</span>
                )}
                <span className="mt-1 block break-words font-semibold text-slate-900 dark:text-slate-100">
                  {deriveDisplayTitle(cluster)}
                </span>
              </span>
              <DetailStatusBadge
                status={cluster.detailStatus}
                className="shrink-0 whitespace-nowrap"
              />
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function GroupedArticles({
  articles,
  onOpen,
  emptyMessage
}: ListProps & { emptyMessage: string }) {
  const groups = groupClustersBySource(articles);
  const labelClasses =
    'inline-flex max-w-[70%] truncate items-center gap-2 py-1 text-base font-semibold text-slate-900 hover:underline dark:text-slate-100';
  return (
    <section className="flex flex-col gap-4">
      {groups.map(({ id, label, url, clusters: grouped }) => (
        <div key={id} className="py-2">
          <div className="space-y-1">
            <header className="flex items-center justify-between gap-4 border-b border-slate-200/60 px-4 py-3 text-base text-slate-900 dark:border-slate-800/70 dark:text-slate-100">
              {url ? (
                <a href={url} target="_blank" rel="noopener noreferrer" className={labelClasses}>
                  <span className="truncate">{label}</span>
                  <span aria-hidden className="text-xs text-slate-500 dark:text-slate-300">
                    ↗
                  </span>
                </a>
              ) : (
                <span className={labelClasses}>{label}</span>
              )}
              <span className="text-xs font-medium text-slate-600 dark:text-slate-300">
                {grouped.length} 件
              </span>
            </header>
            <ArticleList articles={grouped} onOpen={onOpen} />
          </div>
        </div>
      ))}
      {groups.length === 0 && (
        <p className="px-4 py-6 text-sm text-slate-600 dark:text-slate-400">{emptyMessage}</p>
      )}
    </section>
  );
}
