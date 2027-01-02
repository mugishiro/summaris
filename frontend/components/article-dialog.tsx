import { useEffect } from 'react';
import type { ClusterSummary } from '../lib/types';
import { deriveDisplayTitle } from '../lib/cluster-helpers';
import { ArticleTimes } from './article-times';
import { SourceCredits } from './source-credits';

function failureMessage(reason?: string) {
  switch (reason) {
    case 'daily_limit':
      return '本日の要約上限に達しました。日本時間の午前9時に再開します。';
    case 'expired':
      return 'この記事の掲載期間は終了しました。';
    case 'timeout':
      return '処理に時間がかかっています。もう一度押すと進行状況を確認できます。';
    default:
      return '要約を取得できませんでした。30秒ほど待ってから再試行してください。';
  }
}

type Props = {
  article: ClusterSummary;
  onClose: () => void;
  onGenerate: (article: ClusterSummary) => void;
};

export function ArticleDialog({ article, onClose, onGenerate }: Props) {
  const status = article.detailStatus ?? 'partial';
  const summary = article.summaryLong?.trim();
  const hasSummary = summary && (status === 'ready' || status === 'stale');
  const showSummaryButton =
    article.detailFailureReason !== 'expired' && (!hasSummary || status === 'stale');
  const labels = {
    pending: '要約を生成中…',
    failed: '再試行',
    stale: '要約を更新',
    ready: '要約を生成',
    partial: '要約を生成'
  };
  const buttonLabel = labels[status];

  useEffect(() => {
    const previous = document.body.style.overflow;
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose();
    }
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener('keydown', onKey);
    };
  }, [onClose]);
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 px-4 py-10 backdrop-blur-sm dark:bg-slate-950/70"
      onClick={() => onClose()}
    >
      <article
        className="relative max-h-[90vh] w-full max-w-3xl overflow-y-auto bg-white p-6 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-200"
        onClick={(event) => event.stopPropagation()}
      >
        <button
          type="button"
          onClick={() => onClose()}
          aria-label="閉じる"
          className="absolute right-4 top-4 px-2 py-1 text-xl text-slate-700 hover:text-sky-700 dark:text-slate-300"
        >
          ×
        </button>
        <header className="mb-4 flex flex-col gap-2 pr-10">
          <h2 className="line-clamp-2 break-words text-xl font-semibold">
            {deriveDisplayTitle(article)}
          </h2>
          <ArticleTimes cluster={article} />
        </header>
        <section className="flex flex-col gap-6">
          {showSummaryButton && (
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => onGenerate(article)}
                disabled={status === 'pending'}
                className={`px-3 py-2 text-sm font-medium transition ${
                  status === 'pending'
                    ? 'bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
                    : 'bg-sky-700 text-white hover:bg-sky-800'
                }`}
              >
                <span className="flex items-center gap-2">
                  {status === 'pending' && (
                    <span
                      aria-hidden="true"
                      className="inline-flex h-4 w-4 animate-spin rounded-full border-2 border-white/60 border-t-transparent"
                    />
                  )}
                  <span>{buttonLabel}</span>
                </span>
              </button>
            </div>
          )}
          <div className="flex flex-col gap-2">
            {status === 'partial' && (
              <p className="text-sm text-slate-600 dark:text-slate-400">
                要約はまだ生成されていません。上のボタンから生成できます。
              </p>
            )}
            {status === 'failed' && (
              <p role="status" className="text-sm text-rose-700 dark:text-rose-300">
                {failureMessage(article.detailFailureReason)}
              </p>
            )}
            {hasSummary && (
              <p className="whitespace-pre-wrap break-words leading-relaxed text-slate-800 dark:text-slate-200">
                {summary}
              </p>
            )}
          </div>

          <SourceCredits
            sources={article.sources}
            heading="参照記事"
            primaryHeadline={article.headline}
          />
        </section>
      </article>
    </div>
  );
}
