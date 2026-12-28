'use client';

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { normaliseClusterSummary } from '../lib/cluster-helpers';
import { recentSummaries, rememberSummary, requestDetail, watchSummary } from '../lib/summary-requests';
import type { ClusterSummary } from '../lib/types';

function pending(article: ClusterSummary): ClusterSummary {
  return { ...article, detailStatus: 'pending', summaryLong: '', detailFailureReason: undefined };
}

function keepLocal(local: ClusterSummary, fresh: ClusterSummary) {
  if (local.detailStatus === 'pending' && fresh.detailStatus === 'partial') return true;
  if (local.detailStatus === 'ready' && (fresh.detailStatus === 'pending' || fresh.detailStatus === 'partial')) {
    return !fresh.detailRequestedAt || Date.parse(fresh.detailRequestedAt) <= Date.parse(local.updatedAt);
  }
  return Date.parse(fresh.updatedAt) < Date.parse(local.updatedAt);
}

export function useClusterDetails(clusters: ClusterSummary[]) {
  const normalisedClusters = useMemo(() => clusters.map(normaliseClusterSummary), [clusters]);
  const [clusterDetails, setClusterDetails] = useState<Record<string, ClusterSummary>>({});
  const starting = useRef(new Set<string>());
  const watchers = useRef(new Map<string, () => void>());

  // Before painting a cached list after reload, mark recent requests for a
  // fresh detail GET. Only IDs still in the public list can be restored.
  useLayoutEffect(() => {
    const recent = recentSummaries();
    setClusterDetails((previous) => {
      if (!recent.size && !Object.keys(previous).length) return previous;
      const next: Record<string, ClusterSummary> = {};
      for (const fresh of normalisedClusters) {
        const local = previous[fresh.id];
        if (local && (starting.current.has(fresh.id) || keepLocal(local, fresh))) {
          next[fresh.id] = local;
        } else if (!local && recent.has(fresh.id) && fresh.detailStatus === 'partial') {
          next[fresh.id] = pending(fresh);
        }
      }
      return next;
    });
  }, [normalisedClusters]);

  const update = useCallback((article: ClusterSummary) => {
    if (article.detailStatus === 'ready') rememberSummary(article.id);
    setClusterDetails((prev) => ({ ...prev, [article.id]: article }));
  }, []);

  const ensureDetailSummary = useCallback(async (cluster: ClusterSummary) => {
    const { id, detailStatus } = cluster;
    if (cluster.bodySource === 'headline_only' || starting.current.has(id) ||
        detailStatus === 'pending' || detailStatus === 'ready') return;
    starting.current.add(id);
    rememberSummary(id);
    update(pending(cluster));
    try {
      // Next dev compiles the API route on the first click.
      const timeout = process.env.NODE_ENV === 'development' ? 60000 : 15000;
      const result = await requestDetail(id, 'POST', AbortSignal.timeout(timeout));
      update(result ?? { ...cluster, detailStatus: 'failed', detailFailureReason: 'expired' });
    } catch {
      update({ ...cluster, detailStatus: 'failed', detailFailureReason: 'request_failed' });
    } finally {
      starting.current.delete(id);
    }
  }, [update]);

  // Each article owns its timer. Changing dialogs, filters or the list must
  // neither cancel another request nor reset its retry budget.
  useEffect(() => {
    const active = watchers.current;
    const needed = new Set<string>();
    for (const item of normalisedClusters) {
      const article = clusterDetails[item.id] ?? item;
      if (article.detailStatus !== 'pending' || starting.current.has(item.id)) continue;
      needed.add(item.id);
      if (!active.has(item.id)) active.set(item.id, watchSummary(article, update));
    }
    for (const [id, stop] of active) {
      if (!needed.has(id)) {
        stop();
        active.delete(id);
      }
    }
  }, [normalisedClusters, clusterDetails, update]);

  useEffect(() => {
    const active = watchers.current;
    return () => {
      active.forEach((stop) => stop());
      active.clear();
    };
  }, []);

  const getDetailState = useCallback((cluster: ClusterSummary) => {
    const resolved = clusterDetails[cluster.id] ?? cluster;
    const summary = (resolved.summaryLong ?? '').trim();
    const detailStatus = resolved.detailStatus ?? 'partial';
    const hasSummary = summary.length > 0 && (detailStatus === 'ready' || detailStatus === 'stale');
    return {
      summary,
      detailStatus,
      hasSummary,
      isError: detailStatus === 'failed',
      isGenerating: detailStatus === 'pending',
      failureReason: resolved.detailFailureReason,
    };
  }, [clusterDetails]);

  return { normalisedClusters, clusterDetails, ensureDetailSummary, getDetailState };
}
