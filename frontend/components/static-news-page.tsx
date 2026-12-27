'use client';

import { useEffect, useState } from 'react';
import { ClusterDirectory } from './cluster-directory';
import { fetchClustersViaApi } from '../lib/data-sources/api';
import type { ClusterSummary } from '../lib/types';

const REFRESH_MS = 5 * 60 * 1000;

export function StaticNewsPage() {
  const [clusters, setClusters] = useState<ClusterSummary[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let timer: number;
    let dueAt = 0;
    let pending: AbortController | undefined;
    let disposed = false;
    const refresh = async () => {
      window.clearTimeout(timer);
      if (disposed || document.hidden || pending) return;
      const delay = dueAt - Date.now();
      if (delay > 0) {
        timer = window.setTimeout(refresh, delay);
        return;
      }
      const controller = new AbortController();
      pending = controller;
      const timeout = window.setTimeout(() => controller.abort(), 15000);
      try {
        const data = await fetchClustersViaApi({ signal: controller.signal }, 'compact');
        if (disposed) return;
        setClusters(data);
        setFailed(false);
      } catch {
        if (!disposed) setFailed(true);
      } finally {
        window.clearTimeout(timeout);
        pending = undefined;
        dueAt = Date.now() + REFRESH_MS;
        if (!disposed && !document.hidden) timer = window.setTimeout(refresh, REFRESH_MS);
      }
    };
    void refresh();
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('pageshow', refresh);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      pending?.abort();
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('pageshow', refresh);
    };
  }, [attempt]);

  return (
    <>
      {failed && (
        <p role="status" className="text-sm text-slate-500">
          {clusters ? '更新できなかったため、前回の一覧を表示しています。' : 'ニュースを取得できませんでした。'}
          <button className="ml-2 underline" onClick={() => { setFailed(false); setAttempt((value) => value + 1); }}>
            再読み込み
          </button>
        </p>
      )}
      {clusters !== null ? <ClusterDirectory clusters={clusters} /> : !failed && (
        <p role="status" className="text-sm text-slate-500">ニュースを読み込んでいます…</p>
      )}
    </>
  );
}
