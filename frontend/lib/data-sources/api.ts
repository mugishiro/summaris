import { ensureStraitsTimesLink } from '../article-url';
import type { ClusterSummary } from '../types';
import {
  clusterDetailResponseSchema,
  clusterListResponseSchema,
  type ClusterSummarySchema
} from '../schemas';
import { ClusterDataError } from '../errors';

// next dev may inherit the deployed endpoint from an existing .env.local.
const API_BASE_URL =
  process.env.NODE_ENV === 'development'
    ? ''
    : process.env.NEWS_API_BASE_URL || process.env.NEXT_PUBLIC_API_BASE_URL || '';

const CLUSTERS_ENDPOINT = process.env.NEWS_API_CLUSTERS_ENDPOINT ?? '/clusters';

const DEFAULT_REVALIDATE_SECONDS = 300;

export function mapSchemaCluster(cluster: ClusterSummarySchema): ClusterSummary {
  return {
    ...cluster,
    headlineJa: cluster.headlineJa ?? undefined,
    summaryLong: cluster.summaryLong?.trim() ? cluster.summaryLong : undefined,
    createdAt: cluster.createdAt ?? cluster.updatedAt,
    sources: cluster.sources.map((source) => {
      const articleUrl = ensureStraitsTimesLink(source.articleUrl ?? source.url);
      return {
        ...source,
        url: articleUrl ?? source.url ?? undefined,
        articleUrl,
        articleTitle: source.articleTitle ?? cluster.headline
      };
    })
  };
}

function buildApiUrl(path: string): string {
  if (!API_BASE_URL) {
    throw new ClusterDataError('API base URL is not configured', [
      { source: 'api', message: 'API base URL is not configured' }
    ]);
  }
  const base = API_BASE_URL.endsWith('/') ? API_BASE_URL : `${API_BASE_URL}/`;
  const trimmedPath = path.startsWith('/') ? path.slice(1) : path;
  return `${base}${trimmedPath}`;
}

type NextFetchInit = RequestInit & { next?: { revalidate?: number } };

export function isApiConfigured(): boolean {
  return Boolean(API_BASE_URL);
}

export async function fetchClustersViaApi(
  init?: NextFetchInit,
  view?: 'compact'
): Promise<ClusterSummary[]> {
  const endpoint = buildApiUrl(CLUSTERS_ENDPOINT);
  const url = view ? endpoint + (endpoint.includes('?') ? '&' : '?') + 'view=' + view : endpoint;

  const { headers: initHeaders, cache: initCache, ...otherInit } = init ?? {};
  const requestInit: NextFetchInit = {
    ...otherInit,
    headers: {
      Accept: 'application/json',
      ...(initHeaders ?? {})
    },
    cache: initCache ?? 'no-store'
  };
  if (requestInit.next) {
    delete requestInit.next;
  }

  const response = await fetch(url, requestInit);

  if (!response.ok) {
    throw new Error(`Failed to fetch clusters: ${response.status} ${response.statusText}`);
  }

  const raw = await response.json();
  const parsed = clusterListResponseSchema.safeParse(raw);
  if (!parsed.success) {
    throw new ClusterDataError('記事一覧レスポンスの検証に失敗しました。', [
      {
        source: 'api',
        message: parsed.error.message
      }
    ]);
  }

  const payload = parsed.data;
  const clusters = Array.isArray(payload) ? payload : (payload.clusters ?? []);

  // A cached response from an older API can still contain headline-only items.
  return clusters.filter((item) => item.bodySource !== 'headline_only').map(mapSchemaCluster);
}

export async function fetchClusterDetailViaApi(
  id: string,
  init?: NextFetchInit
): Promise<ClusterSummary | null> {
  const trimmed =
    CLUSTERS_ENDPOINT === '/'
      ? 'clusters'
      : CLUSTERS_ENDPOINT.replace(/^\//, '').replace(/\/+$/, '') || 'clusters';

  const detailPath = `${trimmed}/${encodeURIComponent(id)}`;
  const url = buildApiUrl(detailPath);

  const requestInit: NextFetchInit = {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.headers ?? {})
    }
  };

  const isNoStore = requestInit.cache === 'no-store';

  if (!requestInit.next && !isNoStore) {
    requestInit.next = { revalidate: DEFAULT_REVALIDATE_SECONDS };
  }
  if (!requestInit.cache) {
    requestInit.cache = 'default';
  } else if (isNoStore && requestInit.next) {
    delete requestInit.next;
  }

  const response = await fetch(url, requestInit);

  if (response.status === 404) {
    return null;
  }

  if (!response.ok) {
    throw new Error(`Failed to fetch cluster ${id}: ${response.status} ${response.statusText}`);
  }

  if (response.status === 204) {
    return null;
  }

  const raw = await response.json();
  if (raw == null) {
    return null;
  }

  const parsed = clusterDetailResponseSchema.safeParse(raw);
  if (!parsed.success) {
    throw new ClusterDataError('記事詳細レスポンスの検証に失敗しました。', [
      {
        source: 'api',
        message: parsed.error.message
      }
    ]);
  }

  const payload = parsed.data;

  return payload ? mapSchemaCluster(payload) : null;
}

export async function fetchClusterDetailFreshViaApi(id: string): Promise<ClusterSummary | null> {
  return fetchClusterDetailViaApi(id, {
    cache: 'no-store'
  });
}
