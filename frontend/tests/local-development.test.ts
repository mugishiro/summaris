import { NextRequest } from 'next/server';
import { afterEach, expect, test, vi } from 'vitest';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

test('next dev ignores configured services and serves the full summary flow locally', async () => {
  vi.stubEnv('NODE_ENV', 'development');
  vi.stubEnv('NEWS_API_BASE_URL', 'https://example.invalid');
  vi.stubEnv('NEXT_PUBLIC_API_BASE_URL', 'https://example.invalid');
  vi.stubEnv('NEWS_SUMMARY_TABLE_NAME', 'production');
  vi.stubEnv('SUMMARY_TABLE_NAME', 'production');
  const network = vi.fn(() => { throw new Error('unexpected network request'); });
  vi.stubGlobal('fetch', network);
  const api = await import('../lib/api-client');
  const { GET, POST } = await import('../app/api/cluster/[id]/detail/route');
  expect((await import('../lib/dynamodb-clusters')).isDynamoConfigured()).toBe(false);
  expect((await import('../lib/data-sources/api')).isApiConfigured()).toBe(false);
  vi.useFakeTimers();
  const article = (await api.fetchClusterSummaries()).find((row) => row.detailStatus === 'partial')!;
  expect(article.summaryLong).toBe('');
  const params = { params: Promise.resolve({ id: article.id }) };
  const request = new NextRequest('http://localhost/api/cluster/' + article.id + '/detail');
  expect((await POST(request, params)).status).toBe(202);
  expect((await (await GET(request, params)).json()).detailStatus).toBe('pending');
  vi.advanceTimersByTime(2000);
  expect((await api.fetchClusterById(article.id))?.detailStatus).toBe('ready');
  expect((await (await GET(request, params)).json()).summaryLong).toBeTruthy();
  expect((await POST(request, params)).status).toBe(200);
  expect((await POST(request, { params: Promise.resolve({ id: 'unknown' }) })).status).toBe(404);
  expect(network).not.toHaveBeenCalled();
});
