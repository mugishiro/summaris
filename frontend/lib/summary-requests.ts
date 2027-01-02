import { normaliseClusterSummary } from './cluster-helpers';
import { mapSchemaCluster } from './data-sources/api';
import { clusterDetailResponseSchema } from './schemas';
import type { ClusterSummary } from './types';

const POLL_DELAYS = [1000, 2000, 4000, 8000, 10000];
const MAX_POLL_ATTEMPTS = 25;
const STORAGE_KEY = 'news.recentSummaries';
// Cover the 30-second list cache and an in-flight request during a reload.
const RECENT_MS = 120_000;

export function recentSummaries(): Map<string, number> {
  try {
    const entries = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '[]');
    const now = Date.now();
    return new Map(
      entries.filter(
        ([id, until]: [string, number]) =>
          typeof id === 'string' &&
          Number.isFinite(until) &&
          until > now &&
          until <= now + RECENT_MS
      )
    );
  } catch {
    return new Map();
  }
}

export function rememberSummary(id: string) {
  try {
    const recent = recentSummaries();
    recent.set(id, Date.now() + RECENT_MS);
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify([...recent]));
  } catch {
    // Storage is optional. Polling still works in the current page.
  }
}

export async function requestDetail(id: string, method: 'GET' | 'POST', signal: AbortSignal) {
  const response = await fetch(`/api/cluster/${encodeURIComponent(id)}/detail`, {
    method,
    cache: 'no-store',
    keepalive: method === 'POST',
    signal
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Detail request failed (${response.status})`);
  const raw = await response.json();
  const cluster = clusterDetailResponseSchema.parse(raw);
  if (!cluster) return null;
  if (cluster.id !== id) throw new Error('Unexpected article ID');
  return normaliseClusterSummary(mapSchemaCluster(cluster));
}

export function watchSummary(article: ClusterSummary, onFinish: (result: ClusterSummary) => void) {
  let timer: number;
  let controller: AbortController | null = null;
  let attempts = 0;

  const fail = (reason: string) =>
    onFinish({ ...article, detailStatus: 'failed', detailFailureReason: reason });
  const schedule = () => {
    if (document.hidden) return;
    timer = window.setTimeout(poll, POLL_DELAYS[Math.min(attempts, POLL_DELAYS.length - 1)]);
  };
  const poll = async () => {
    if (document.hidden || controller) return;
    const request = new AbortController();
    controller = request;
    const timeout = window.setTimeout(() => request.abort(), 15000);
    try {
      const result = await requestDetail(article.id, 'GET', request.signal);
      if (controller !== request) return;
      if (!result) return fail('expired');
      // An immediate reload can beat the POST to the database.
      if (result.detailStatus === 'partial') {
        if (attempts >= 3) return fail('request_failed');
      } else if (result.detailStatus !== 'pending') {
        onFinish(result);
        return;
      }
    } catch {
      if (controller !== request) return;
    } finally {
      window.clearTimeout(timeout);
      if (controller === request) controller = null;
    }
    if (++attempts >= MAX_POLL_ATTEMPTS) return fail('timeout');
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
}
