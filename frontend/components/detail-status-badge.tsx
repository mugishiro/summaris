'use client';

import type { ClusterSummary } from '../lib/types';

type StatusMeta = {
  label: string;
  className: string;
  spinner?: boolean;
};

const STATUS_META: Record<Exclude<ClusterSummary['detailStatus'], undefined | null>, StatusMeta> = {
  ready: {
    label: '要約済み',
    className: 'text-emerald-700 dark:text-emerald-300',
  },
  stale: {
    label: '更新推奨',
    className: 'text-amber-700 dark:text-amber-300',
  },
  pending: {
    label: '生成中…',
    className: 'text-sky-700 dark:text-sky-300',
    spinner: true,
  },
  failed: {
    label: '生成失敗',
    className: 'text-rose-700 dark:text-rose-300',
  },
  partial: {
    label: '未生成',
    className: 'text-slate-500 dark:text-slate-400',
  },
};

const DEFAULT_META: StatusMeta = {
  label: '未生成',
  className: 'text-slate-500 dark:text-slate-400',
};

function resolveMeta(status?: ClusterSummary['detailStatus']): StatusMeta {
  if (!status) {
    return DEFAULT_META;
  }
  return STATUS_META[status] ?? DEFAULT_META;
}

type DetailStatusBadgeProps = {
  status?: ClusterSummary['detailStatus'];
  bodySource?: ClusterSummary['bodySource'];
  className?: string;
};

export function DetailStatusBadge({ status, bodySource, className = '' }: DetailStatusBadgeProps) {
  const meta = bodySource === 'headline_only' && status !== 'ready' && status !== 'stale'
    ? { ...DEFAULT_META, label: '見出しのみ' }
    : resolveMeta(status);
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 text-xs font-medium ${meta.className} ${className}`}
    >
      {meta.spinner ? (
        <span
          className="h-1.5 w-1.5 animate-spin rounded-full border border-current border-t-transparent"
          aria-hidden="true"
        />
      ) : (
        <span className="h-1.5 w-1.5 rounded-full bg-current opacity-80" aria-hidden="true" />
      )}
      {meta.label}
    </span>
  );
}
