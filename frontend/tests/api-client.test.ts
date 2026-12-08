import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const cluster = {
  id: 'bbc-world-sample',
  headline: 'Sample headline',
  headlineJa: '日本語に翻訳した見出し',
  updatedAt: '2026-12-07T00:00:00Z',
  importance: 'medium',
  topics: [],
  sources: [{ id: 'bbc-world', name: 'BBC World News', url: 'https://example.com/article' }]
};

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv('NEWS_API_BASE_URL', 'https://news-api.example.test/prod/');
  vi.stubEnv('NEWS_SUMMARY_TABLE_NAME', '');
  vi.stubEnv('SUMMARY_TABLE_NAME', '');
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe('API client without a deployed backend', () => {
  test('loads and normalises a list from the configured API', async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ clusters: [cluster] }));
    vi.stubGlobal('fetch', fetchMock);
    const { fetchClusterSummariesStrict } = await import('../lib/api-client');

    const clusters = await fetchClusterSummariesStrict();

    expect(fetchMock).toHaveBeenCalledWith(
      'https://news-api.example.test/prod/clusters',
      expect.objectContaining({ cache: 'no-store' })
    );
    expect(clusters[0]).toMatchObject({
      id: cluster.id,
      headline: cluster.headline,
      headlineJa: cluster.headlineJa,
      createdAt: cluster.updatedAt,
      sources: [{ articleUrl: cluster.sources[0].url }]
    });
  });

  test('loads an individual cluster from a wrapped detail response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ cluster })));
    const { fetchClusterById } = await import('../lib/api-client');

    expect(await fetchClusterById(cluster.id)).toMatchObject({ id: cluster.id });
  });

  test('reports unavailable APIs instead of silently returning sample articles', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 503 })));
    const { fetchClusterSummariesStrict } = await import('../lib/api-client');

    await expect(fetchClusterSummariesStrict()).rejects.toMatchObject({
      name: 'ClusterDataError',
      failures: [{ source: 'api', message: expect.stringContaining('503') }]
    });
  });

  test('rejects malformed API responses', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ clusters: [{ id: '' }] })));
    const { fetchClusterSummariesStrict } = await import('../lib/api-client');

    await expect(fetchClusterSummariesStrict()).rejects.toMatchObject({ name: 'ClusterDataError' });
  });
});
