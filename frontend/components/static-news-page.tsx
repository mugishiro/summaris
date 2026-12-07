'use client';

import { useEffect, useState } from 'react';
import { ClusterDirectory } from './cluster-directory';
import { fetchClustersViaApi } from '../lib/data-sources/api';
import type { ClusterSummary } from '../lib/types';

export function StaticNewsPage() {
  const [clusters, setClusters] = useState<ClusterSummary[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    setFailed(false);
    fetchClustersViaApi()
      .then((data) => { if (active) setClusters(data); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [attempt]);

  if (failed) {
    return (
      <div role="alert" className="space-y-4 text-sm">
        <p>ニュースを取得できませんでした。</p>
        <button className="rounded border px-4 py-2" onClick={() => setAttempt((value) => value + 1)}>
          再読み込み
        </button>
      </div>
    );
  }
  if (clusters === null) {
    return <p role="status" className="text-sm text-slate-500">ニュースを読み込んでいます…</p>;
  }
  return <ClusterDirectory clusters={clusters} />;
}
