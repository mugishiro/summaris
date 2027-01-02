'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useClusterDetails } from '../hooks/use-cluster-details';
import { useToday } from '../hooks/use-today';
import {
  SOURCE_CATEGORY_OPTIONS,
  VIEW_OPTIONS,
  articlesForDay,
  inRegion,
  type SourceCategory,
  type ViewMode
} from '../lib/article-filters';
import type { ClusterSummary } from '../lib/types';
import { ArticleDialog } from './article-dialog';
import { ArticleList, GroupedArticles } from './article-list';

export function ClusterDirectory({ clusters }: { clusters: ClusterSummary[] }) {
  const today = useToday();
  const [activeId, setActiveId] = useState<string | null>(null);
  const close = useCallback(() => setActiveId(null), []);
  const { articles, ensureDetailSummary } = useClusterDetails(clusters);
  const [sourceCategory, setSourceCategory] = useState<SourceCategory>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('today');

  const filtered = useMemo(
    () => articles.filter((article) => inRegion(article, sourceCategory)),
    [articles, sourceCategory]
  );
  const active = filtered.find((article) => article.id === activeId);
  useEffect(() => {
    if (activeId && !active) close();
  }, [activeId, active, close]);

  // Count each article once, before grouping it by one or more sources.
  const visible = useMemo(
    () => articlesForDay(filtered, viewMode, today),
    [filtered, viewMode, today]
  );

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
            合計 {visible.length} 件
          </output>
        </div>
      </section>

      {viewMode === 'latest' ? (
        <section>
          {visible.length > 0 ? (
            <ArticleList articles={visible} onOpen={setActiveId} showSource />
          ) : (
            <p className="px-4 py-2 text-xs text-slate-500">取得済みの記事がまだありません。</p>
          )}
        </section>
      ) : (
        <GroupedArticles
          articles={visible}
          onOpen={setActiveId}
          emptyMessage={
            viewMode === 'today' ? '今日の記事はありません。' : '昨日の記事はありません。'
          }
        />
      )}
      {active && (
        <ArticleDialog article={active} onGenerate={ensureDetailSummary} onClose={close} />
      )}
    </div>
  );
}
