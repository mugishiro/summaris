import { expect, test, vi } from 'vitest';

const send = vi.fn();
vi.mock('@aws-sdk/lib-dynamodb', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@aws-sdk/lib-dynamodb')>()),
  DynamoDBDocumentClient: { from: () => ({ send }) },
}));

test('direct DynamoDB reads preserve body sources and hide expired articles', async () => {
  vi.stubEnv('NEWS_SUMMARY_TABLE_NAME', 'news-test');
  const item = { pk: 'SOURCE#bbc-world', title: 'News' };
  send.mockResolvedValueOnce({
    Items: [
      { ...item, sk: 'ITEM#one', metrics: { fallback: 'rss' } },
      { ...item, sk: 'ITEM#two', metrics: { body_unavailable: 403 } },
      { ...item, sk: 'ITEM#expired', expires_at: 1, detail_status: 'ready' },
    ],
  });
  try {
    const { fetchDynamoClusters } = await import('../lib/dynamodb-clusters');
    const rows = await fetchDynamoClusters();
    expect(rows).toHaveLength(2);
    expect(rows.map((r) => r.bodySource).sort()).toEqual(['headline_only', 'rss']);
  } finally {
    send.mockReset();
    vi.unstubAllEnvs();
  }
});
