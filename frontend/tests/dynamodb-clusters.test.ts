import { expect, test, vi } from 'vitest';

const send = vi.fn();
vi.mock('@aws-sdk/lib-dynamodb', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@aws-sdk/lib-dynamodb')>()),
  DynamoDBDocumentClient: { from: () => ({ send }) },
}));

test('direct reads hide unusable articles and apply the limit in acquisition order across pages', async () => {
  vi.resetModules();
  vi.stubEnv('NEWS_ARTICLE_INDEX_NAME', '');
  vi.stubEnv('NEWS_SUMMARY_TABLE_NAME', 'news-test');
  vi.stubEnv('NEWS_FRONTEND_CLUSTER_LIMIT', '2');
  const item = { pk: 'SOURCE#bbc-world', title: 'News' };
  send.mockResolvedValueOnce({
    Items: [
      { ...item, sk: 'ITEM#one', created_at: 2, metrics: { fallback: 'rss' } },
      { ...item, sk: 'ITEM#old', created_at: 1, updated_at: 9999 },
      { ...item, sk: 'ITEM#two', metrics: { body_unavailable: 403 } },
      { ...item, sk: 'ITEM#expired', expires_at: 1, detail_status: 'ready' },
    ],
    LastEvaluatedKey: { pk: 'SOURCE#bbc-world', sk: 'ITEM#expired' },
  }).mockResolvedValueOnce({
    Items: [{ ...item, sk: 'ITEM#new', created_at: 3, metrics: { fetch_seconds: 1 } }],
  });
  try {
    const { fetchDynamoClusters } = await import('../lib/dynamodb-clusters');
    const rows = await fetchDynamoClusters();
    expect(rows).toHaveLength(2);
    expect(rows.map((r) => r.id)).toEqual(['new', 'one']);
    expect(rows.map((r) => r.bodySource)).toEqual(['article', 'rss']);
  } finally {
    send.mockReset();
    vi.unstubAllEnvs();
  }
});

test('direct index reads request only remaining rows and stop after the limit', async () => {
  vi.resetModules();
  vi.stubEnv('NEWS_SUMMARY_TABLE_NAME', 'news-test');
  vi.stubEnv('NEWS_ARTICLE_INDEX_NAME', 'public-by-acquisition');
  vi.stubEnv('NEWS_FRONTEND_CLUSTER_LIMIT', '2');
  const item = { pk: 'SOURCE#bbc-world', title: 'News' };
  const cursor = { pk: item.pk, sk: 'ITEM#first' };
  send.mockResolvedValueOnce({ Items: [{ ...item, sk: 'ITEM#first', created_at: 3 }], LastEvaluatedKey: cursor })
    .mockResolvedValueOnce({ Items: [{ ...item, sk: 'ITEM#second', created_at: 2 }], LastEvaluatedKey: cursor });
  try {
    const { fetchDynamoClusters } = await import('../lib/dynamodb-clusters');
    expect((await fetchDynamoClusters()).map((row) => row.id)).toEqual(['first', 'second']);
    expect(send).toHaveBeenCalledTimes(2);
    expect(send.mock.calls[0][0].input).toMatchObject({ IndexName: 'public-by-acquisition', Limit: 2 });
    expect(send.mock.calls[1][0].input).toMatchObject({ ExclusiveStartKey: cursor, Limit: 1 });
  } finally {
    send.mockReset();
    vi.unstubAllEnvs();
  }
});
