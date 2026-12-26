'use client';

import Link from 'next/link';
import { ArticleTimes } from './article-times';
import { deriveDisplayTitle } from '../lib/cluster-helpers';

import type { ClusterSummary } from '../lib/types';
import { SourceCredits } from './source-credits';
import { DetailStatusBadge } from './detail-status-badge';

export function ClusterCard({ cluster }: { cluster: ClusterSummary }) {
  const summary = cluster.summaryLong?.trim();
  return (
    <article className="flex flex-col gap-4 py-5">
      <Link
        href={`/cluster/${cluster.id}`}
        className="line-clamp-2 break-words text-lg font-semibold text-slate-900 transition-colors hover:text-sky-600 dark:text-slate-100 dark:hover:text-sky-200"
      >
        {deriveDisplayTitle(cluster)}
      </Link>
      <DetailStatusBadge status={cluster.detailStatus} bodySource={cluster.bodySource} className="self-start" />
      {cluster.bodySource === 'rss' && <p className="text-xs">要約には配信元のRSSの抜粋を使用します。</p>}
      {(summary || cluster.bodySource !== 'headline_only') && (
        <p className="break-words text-sm leading-relaxed text-slate-700 dark:text-slate-300">
          {summary || '要約はまだ生成されていません。'}
        </p>
      )}
      <div className="flex flex-col gap-2 text-sm text-slate-600 dark:text-slate-400">
        <ArticleTimes cluster={cluster} />
        <SourceCredits sources={cluster.sources} primaryHeadline={cluster.headline}
          linkLabel={cluster.bodySource === 'headline_only' ? '元記事を読む' : undefined} />
      </div>
    </article>
  );
}
