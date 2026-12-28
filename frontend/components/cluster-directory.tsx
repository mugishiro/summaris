'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';

import { useClusterDetails } from '../hooks/use-cluster-details';
import {
  compareByAcquisition,
  deriveDisplayTitle,
  getRegistrationTimestamp,
  groupClustersBySource,
  type SourceGroup,
} from '../lib/cluster-helpers';
import type { ClusterSummary } from '../lib/types';
import { ArticleTimes } from './article-times';
import { DetailStatusBadge } from './detail-status-badge';
import { SourceCredits } from './source-credits';

type ViewMode = 'today' | 'yesterday' | 'latest';

type ViewOption = {
  label: string;
  key: ViewMode;
};

type SourceCategory = 'all' | 'domestic' | 'europe' | 'middle-east' | 'asia' | 'africa';

type SourceCategoryOption = {
  key: SourceCategory;
  label: string;
};

const SOURCE_CATEGORY_OPTIONS: SourceCategoryOption[] = [
  { key: 'all', label: 'すべて' },
  { key: 'domestic', label: '国内' },
  { key: 'europe', label: '欧州' },
  { key: 'middle-east', label: '中東' },
  { key: 'asia', label: 'アジア' },
  { key: 'africa', label: 'アフリカ' },
];

const SOURCE_CATEGORY_SETS: Record<SourceCategory, ReadonlySet<string>> = {
  all: new Set(),
  domestic: new Set(['nhk-news']),
  europe: new Set(['bbc-world', 'dw-world', 'el-pais']),
  'middle-east': new Set(['al-jazeera-english']),
  asia: new Set(['straits-times', 'times-of-india']),
  africa: new Set(['allafrica-latest', 'africanews']),
};

const VIEW_OPTIONS: ViewOption[] = [
  { label: '今日', key: 'today' },
  { label: '昨日', key: 'yesterday' },
  { label: '取得順', key: 'latest' },
];

type Props = {
  clusters: ClusterSummary[];
};

function localMidnight() {
  return new Date().setHours(0, 0, 0, 0);
}

function useToday() {
  const [today, setToday] = useState(localMidnight);
  useEffect(() => {
    let timer: number;
    const sync = () => {
      window.clearTimeout(timer);
      if (document.hidden) return;
      setToday(localMidnight());
      const next = new Date().setHours(24, 0, 0, 0);
      timer = window.setTimeout(sync, next - Date.now());
    };
    sync();
    document.addEventListener('visibilitychange', sync);
    window.addEventListener('pageshow', sync);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', sync);
      window.removeEventListener('pageshow', sync);
    };
  }, []);
  return today;
}

export function ClusterDirectory({ clusters }: Props) {
  const today = useToday();
  const [activeClusterId, setActiveClusterId] = useState<string | null>(null);
  const { normalisedClusters, clusterDetails, ensureDetailSummary, getDetailState } =
    useClusterDetails(clusters);
  const [sourceCategory, setSourceCategory] = useState<SourceCategory>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('today');
  const filteredClusters = useMemo(() => {
    if (sourceCategory === 'all') {
      return normalisedClusters;
    }
    const allowed = SOURCE_CATEGORY_SETS[sourceCategory];
    return normalisedClusters.filter((cluster) =>
      cluster.sources.some((source) => allowed.has(source.id))
    );
  }, [normalisedClusters, sourceCategory]);

  useEffect(() => {
    if (activeClusterId && !filteredClusters.some((cluster) => cluster.id === activeClusterId)) {
      setActiveClusterId(null);
    }
  }, [filteredClusters, activeClusterId]);
  const baseClusterMap = useMemo(() => {
    const map = new Map<string, ClusterSummary>();
    normalisedClusters.forEach((cluster) => map.set(cluster.id, cluster));
    return map;
  }, [normalisedClusters]);

  const latestClusters = useMemo(() => {
    return [...filteredClusters].sort(compareByAcquisition);
  }, [filteredClusters]);

  const visibleClusters = useMemo(() => {
    if (viewMode === 'latest') return latestClusters;
    const day = new Date(today);
    if (viewMode === 'yesterday') day.setDate(day.getDate() - 1);
    const start = day.getTime();
    const end = day.setDate(day.getDate() + 1);
    return latestClusters.filter((item) => {
      const acquired = getRegistrationTimestamp(item);
      return item.sources.length > 0 && acquired >= start && acquired < end;
    });
  }, [latestClusters, today, viewMode]);

  // One article may appear under several sources. Count it before grouping.
  const sourceGroups = useMemo(
    () => viewMode === 'latest' ? [] : groupClustersBySource(visibleClusters),
    [viewMode, visibleClusters]
  );

  const activeCluster = activeClusterId
    ? clusterDetails[activeClusterId] ?? baseClusterMap.get(activeClusterId) ?? null
    : null;

  const handleOpenCluster = useCallback(
    (clusterId: string) => {
      setActiveClusterId(clusterId);
    },
    [setActiveClusterId]
  );

  const renderArticles = useCallback(
    (items: ClusterSummary[], showSource = false) => (
      <ul className="max-h-[60vh] overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800">
        {items.map((item) => {
          const cluster = clusterDetails[item.id] ?? item;
          return (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => handleOpenCluster(item.id)}
                className="flex w-full items-start gap-3 px-4 py-3 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800/60"
              >
                <span className="min-w-0 flex-1">
                  <ArticleTimes cluster={cluster} compact />
                  {showSource && <span className="text-xs text-slate-500"> ・ {cluster.sources[0]?.name}</span>}
                  <span className="mt-1 block break-words font-semibold text-slate-900 dark:text-slate-100">
                    {deriveDisplayTitle(cluster)}
                  </span>
                </span>
                <DetailStatusBadge status={cluster.detailStatus}
                  className="shrink-0 whitespace-nowrap" />
              </button>
            </li>
          );
        })}
      </ul>
    ),
    [clusterDetails, handleOpenCluster]
  );

  const renderSourceGroups = useCallback(
    (groups: SourceGroup[], emptyMessage: string) => (
      <section className="flex flex-col gap-4">
        {groups.map(({ id, label, url, clusters: grouped }) => (
          <div
            key={id}
            className="py-2"
          >
            <div className="space-y-1">
            <header className="flex items-center justify-between gap-4 border-b border-slate-200/60 px-4 py-3 text-base text-slate-900 dark:border-slate-800/70 dark:text-slate-100">
              {(() => {
                const resolvedUrl = url || grouped[0]?.sources?.find((s) => s.id === id)?.url;
                const labelClasses =
                  'inline-flex items-center gap-2 py-1 text-base font-semibold text-slate-900 hover:underline dark:text-slate-100';
                if (resolvedUrl) {
                  return (
                    <a href={resolvedUrl} target="_blank" rel="noopener noreferrer" className={`${labelClasses} max-w-[70%] truncate`}>
                      <span className="truncate">{label}</span>
                      <span aria-hidden className="text-xs text-slate-500 dark:text-slate-300">
                        ↗
                      </span>
                    </a>
                  );
                }
                return (
                  <span className={`${labelClasses} max-w-[70%] truncate`}>
                    {label}
                  </span>
                );
              })()}
              <span className="text-xs font-medium text-slate-600 dark:text-slate-300">{grouped.length} 件</span>
            </header>
            {renderArticles(grouped)}
            </div>
          </div>
        ))}
        {groups.length === 0 && (
          <p className="px-4 py-6 text-sm text-slate-600 dark:text-slate-400">
            {emptyMessage}
          </p>
        )}
      </section>
    ),
    [renderArticles]
  );

  const activeClusterDetailState = activeCluster
    ? getDetailState(activeCluster)
    : null;
  const showSummaryButton = activeClusterDetailState &&
    activeClusterDetailState.failureReason !== 'expired' &&
    (!activeClusterDetailState.hasSummary || activeClusterDetailState.detailStatus === 'stale');

  useEffect(() => {
    if (activeClusterId) {
      const handler = (event: KeyboardEvent) => {
        if (event.key === 'Escape') {
          setActiveClusterId(null);
        }
      };
      document.body.style.overflow = 'hidden';
      window.addEventListener('keydown', handler);
      return () => {
        document.body.style.overflow = '';
        window.removeEventListener('keydown', handler);
      };
    }
    document.body.style.overflow = '';
    return () => {
      document.body.style.overflow = '';
    };
  }, [activeClusterId]);

  return (
    <div className="flex flex-col gap-6">
      <section className="text-sm">
        <div className="flex flex-wrap gap-2">
          {SOURCE_CATEGORY_OPTIONS.map((option) => {
            const isActive = sourceCategory === option.key;
            return (
              <button
                key={option.key}
                type="button"
                aria-pressed={isActive}
                onClick={() => setSourceCategory(option.key)}
                className={`px-3 py-2 text-sm font-medium transition ${
                  isActive
                    ? 'text-emerald-700 underline decoration-2 underline-offset-8 dark:text-emerald-300'
                    : 'text-slate-700 hover:underline dark:text-slate-300'
                }`}
              >
                {option.label}
              </button>
            );
          })}
        </div>
      </section>

      <section className="text-sm">
        <div className="flex flex-wrap items-center gap-2">
          {VIEW_OPTIONS.map((option) => {
            const isActive = viewMode === option.key;
            return (
              <button
                key={option.key}
                type="button"
                aria-pressed={isActive}
                onClick={() => setViewMode(option.key)}
                className={`px-3 py-2 text-sm font-medium transition ${
                  isActive
                    ? 'text-sky-700 underline decoration-2 underline-offset-8 dark:text-sky-300'
                    : 'text-slate-700 hover:underline dark:text-slate-300'
                }`}
              >
                {option.label}
              </button>
            );
          })}
          <output
            aria-label="表示中の記事数"
            className="ml-auto whitespace-nowrap pr-3 text-sm tabular-nums text-slate-600 dark:text-slate-300"
          >
            合計 {visibleClusters.length} 件
          </output>
        </div>
      </section>

      {viewMode === 'latest' ? (
        <section>
          {visibleClusters.length > 0 ? renderArticles(visibleClusters, true) : (
            <p className="px-4 py-2 text-xs text-slate-500">取得済みの記事がまだありません。</p>
          )}
        </section>
      ) : (
        renderSourceGroups(sourceGroups, viewMode === 'today' ? '今日の記事はありません。' : '昨日の記事はありません。')
      )}

      {activeCluster && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 px-4 py-10 backdrop-blur-sm dark:bg-slate-950/70"
          onClick={() => setActiveClusterId(null)}
        >
          <article
            className="relative max-h-[90vh] w-full max-w-3xl overflow-y-auto bg-white p-6 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-200"
            onClick={(event) => event.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => setActiveClusterId(null)}
              aria-label="閉じる"
              className="absolute right-4 top-4 px-2 py-1 text-xl text-slate-700 hover:text-sky-700 dark:text-slate-300"
            >
              ×
            </button>
            <header className="mb-4 flex flex-col gap-2 pr-10">
              <h2 className="line-clamp-2 break-words text-xl font-semibold">{deriveDisplayTitle(activeCluster)}</h2>
              <ArticleTimes cluster={activeCluster} />
            </header>
            <section className="flex flex-col gap-6">
              {activeClusterDetailState && (
                <>
                  {showSummaryButton && (
                    <div className="flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={() => ensureDetailSummary(activeCluster)}
                        disabled={activeClusterDetailState.isGenerating}
                        className={`px-3 py-2 text-sm font-medium transition ${
                          activeClusterDetailState.isGenerating
                            ? 'bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
                            : 'bg-sky-700 text-white hover:bg-sky-800'
                        }`}
                      >
                        <span className="flex items-center gap-2">
                          {activeClusterDetailState.isGenerating && (
                            <span
                              aria-hidden="true"
                              className="inline-flex h-4 w-4 animate-spin rounded-full border-2 border-white/60 border-t-transparent"
                            />
                          )}
                          <span>
                            {activeClusterDetailState.isGenerating ? '要約を生成中…' : activeClusterDetailState.isError ? '再試行' : activeClusterDetailState.detailStatus === 'stale' ? '要約を更新' : '要約を生成'}
                          </span>
                        </span>
                      </button>
                    </div>
                  )}
                  <div className="flex flex-col gap-2">
                    {activeClusterDetailState.detailStatus === 'partial' && (
                      <p className="text-sm text-slate-600 dark:text-slate-400">
                        要約はまだ生成されていません。上のボタンから生成できます。
                      </p>
                    )}
                    {activeClusterDetailState.isError && (
                      <p role="status" className="text-sm text-rose-700 dark:text-rose-300">
                        {activeClusterDetailState.failureReason === 'daily_limit'
                          ? '本日の要約上限に達しました。日本時間の午前9時に再開します。'
                          : activeClusterDetailState.failureReason === 'expired'
                            ? 'この記事の掲載期間は終了しました。'
                            : activeClusterDetailState.failureReason === 'timeout'
                              ? '処理に時間がかかっています。もう一度押すと進行状況を確認できます。'
                              : '要約を取得できませんでした。30秒ほど待ってから再試行してください。'}
                      </p>
                    )}
                    {activeClusterDetailState.hasSummary && (
                      <p className="whitespace-pre-wrap break-words leading-relaxed text-slate-800 dark:text-slate-200">
                        {activeClusterDetailState.summary}
                      </p>
                    )}
                  </div>
                </>
              )}
              <SourceCredits
                sources={activeCluster.sources}
                heading="参照記事"
                primaryHeadline={activeCluster.headline}
              />
            </section>
          </article>
        </div>
      )}
    </div>
  );
}
