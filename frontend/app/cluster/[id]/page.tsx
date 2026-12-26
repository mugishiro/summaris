import Link from 'next/link';
import { notFound } from 'next/navigation';

import { fetchClusterById } from '../../../lib/api-client';
import { deriveDisplayTitle } from '../../../lib/cluster-helpers';
import { ArticleTimes } from '../../../components/article-times';
import { SourceCredits } from '../../../components/source-credits';

export const dynamic = 'force-dynamic';
export const dynamicParams = true;

export default async function ClusterDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const cluster = await fetchClusterById(id);

  if (!cluster) {
    notFound();
  }

  return (
    <div className="flex flex-col gap-6">
      <nav className="text-sm text-slate-400">
        <Link href="/" className="underline hover:text-sky-300">
          ← 一覧へ戻る
        </Link>
      </nav>
      <header className="flex flex-col gap-2">
        <h1 className="text-2xl font-semibold text-slate-100">{deriveDisplayTitle(cluster)}</h1>
        <div className="flex flex-wrap items-center gap-3 text-sm text-slate-400">
          <ArticleTimes cluster={cluster} />
        </div>
      </header>
      <section className="text-sm leading-relaxed text-slate-300">
        <h2 className="mb-2 text-lg font-semibold text-slate-100">要約</h2>
        {cluster.bodySource === 'rss' && <p>要約には配信元のRSSの抜粋を使用します。</p>}
        <p>{cluster.summaryLong?.trim() || (cluster.bodySource === 'headline_only'
          ? '本文を取得できなかったため、見出しのみ掲載しています。'
          : '要約はまだ生成されていません。')}</p>
      </section>
      <section className="text-sm text-slate-300">
        <h3 className="mb-3 text-base font-semibold text-slate-100">参照ソース</h3>
        <SourceCredits sources={cluster.sources} primaryHeadline={cluster.headline}
          linkLabel={cluster.bodySource === 'headline_only' ? '元記事を読む' : undefined} />
      </section>
    </div>
  );
}
