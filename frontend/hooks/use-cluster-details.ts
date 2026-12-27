'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { normaliseClusterSummary } from '../lib/cluster-helpers';
import { clusterSummarySchema } from '../lib/schemas';
import { mapSchemaCluster } from '../lib/data-sources/api';
import type { ClusterSummary } from '../lib/types';

const POLL_DELAYS = [1000, 2000, 4000, 8000, 10000];
const MAX_POLL_ATTEMPTS = 25;

async function requestDetail(id: string, method: 'GET' | 'POST', signal?: AbortSignal) {
  const response = await fetch(`/api/cluster/${encodeURIComponent(id)}/detail`, {
    method,
    cache: 'no-store',
    signal,
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Detail request failed (${response.status})`);
  const raw = await response.json();
  const cluster = clusterSummarySchema.parse(raw?.cluster ?? raw?.data ?? raw);
  if (!cluster || cluster.id !== id) throw new Error('Unexpected article ID');
  return normaliseClusterSummary(mapSchemaCluster(cluster));
}

export function useClusterDetails(clusters: ClusterSummary[], activeId: string | null) {
  const normalisedClusters = useMemo(() => clusters.map(normaliseClusterSummary), [clusters]);
  const [clusterDetails, setClusterDetails] = useState<Record<string, ClusterSummary>>({});
  const starting = useRef(new Set<string>());

  useEffect(() => {
    // A cached list may lag behind an in-flight request or a completed summary.
    // Let newer server data take over, including expired summaries.
    setClusterDetails((previous) => {
      if (!Object.keys(previous).length) return previous;
      const current = new Map(normalisedClusters.map((item) => [item.id, item]));
      const retained = Object.entries(previous).filter(([id, local]) => {
        const fresh = current.get(id);
        if (!fresh) return false;
        if (starting.current.has(id)) return true;
        if (local.detailStatus === 'pending' && fresh.detailStatus === 'partial') return true;
        if (local.detailStatus === 'ready' && ['pending', 'partial'].includes(fresh.detailStatus ?? 'partial')) {
          return !fresh.detailRequestedAt || Date.parse(fresh.detailRequestedAt) <= Date.parse(local.updatedAt);
        }
        return Date.parse(fresh.updatedAt) < Date.parse(local.updatedAt);
      });
      return Object.fromEntries(retained);
    });
  }, [normalisedClusters]);

  const update = useCallback((id: string, changes: Partial<ClusterSummary>) => {
    setClusterDetails((prev) => {
      // A page reload can start polling before this tab has ever sent a POST.
      const article = prev[id] ?? normalisedClusters.find((item) => item.id === id);
      if (!article) return prev;
      return { ...prev, [id]: { ...article, ...changes } };
    });
  }, [normalisedClusters]);

  const ensureDetailSummary = useCallback(async (cluster: ClusterSummary) => {
    const { id, detailStatus } = cluster;
    if (cluster.bodySource === 'headline_only' || starting.current.has(id) ||
        detailStatus === 'pending' || detailStatus === 'ready') return;
    starting.current.add(id);
    update(id, { ...cluster, detailStatus: 'pending', summaryLong: '', detailFailureReason: undefined });
    try {
      const result = await requestDetail(id, 'POST', AbortSignal.timeout(15000));
      update(id, result ?? { detailStatus: 'failed', detailFailureReason: 'expired' });
    } catch {
      update(id, { detailStatus: 'failed', detailFailureReason: 'request_failed' });
    } finally {
      starting.current.delete(id);
    }
  }, [update]);

  const active = activeId
    ? clusterDetails[activeId] ?? normalisedClusters.find((cluster) => cluster.id === activeId)
    : undefined;
  const pendingId = active?.detailStatus === 'pending' ? active.id : null;
  useEffect(() => {
    if (!pendingId) return;
    const id = pendingId;
    let timer: number;
    let controller: AbortController | null = null;
    let attempts = 0;

    const schedule = () => {
      if (document.hidden) return;
      timer = window.setTimeout(poll, POLL_DELAYS[Math.min(attempts, POLL_DELAYS.length - 1)]);
    };
    const poll = async () => {
      if (document.hidden) return;
      if (starting.current.has(id)) {
        schedule();
        return;
      }
      const request = new AbortController();
      controller = request;
      const timeout = window.setTimeout(() => request.abort(), 15000);
      try {
        const result = await requestDetail(id, 'GET', request.signal);
        if (controller !== request) return;
        if (!result) {
          update(id, { detailStatus: 'failed', detailFailureReason: 'expired' });
          return;
        }
        if (result.detailStatus !== 'pending') {
          update(id, result);
          return;
        }
      } catch {
        if (controller !== request) return;
      } finally {
        window.clearTimeout(timeout);
      }
      if (++attempts >= MAX_POLL_ATTEMPTS) {
        update(id, { detailStatus: 'failed', detailFailureReason: 'timeout' });
        return;
      }
      schedule();
    };
    const stop = () => {
      window.clearTimeout(timer);
      controller?.abort();
      controller = null;
    };
    const onVisibility = () => {
      stop();
      if (!document.hidden) void poll();
    };
    schedule();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [pendingId, update]);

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
