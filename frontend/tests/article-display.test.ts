import { expect, test } from 'vitest';

import sources from '../../sources.json';
import { inRegion, SOURCE_CATEGORY_OPTIONS } from '../lib/article-filters';
import { normaliseClusterSummary } from '../lib/cluster-helpers';
import { clusterDetailResponseSchema } from '../lib/schemas';
import type { ClusterSummary } from '../lib/types';

const article: ClusterSummary = {
  id: 'sample',
  headline: 'Headline',
  sources: [],
  createdAt: '2027-01-01T01:00:00Z',
  updatedAt: '2027-01-01T02:00:00Z',
  importance: 'medium',
  topics: [],
};

test('each publisher has a unique ID and an available region filter', () => {
  expect(new Set(sources.map((source) => source.id)).size).toBe(sources.length);
  for (const source of sources) {
    const item = { ...article, sources: [source] };
    const matches = SOURCE_CATEGORY_OPTIONS.filter(({ key }) => inRegion(item, key));
    expect(matches.map(({ key }) => key)).toEqual(['all', source.region]);
  }
});

test('the list and polling client can use the same decoded detail', () => {
  for (const response of [article, { cluster: article }, { data: article }]) {
    expect(clusterDetailResponseSchema.parse(response)).toMatchObject(article);
  }
  expect(clusterDetailResponseSchema.parse({ cluster: null })).toBeNull();
  expect(clusterDetailResponseSchema.safeParse({ unrelated: true }).success).toBe(false);
});

test('a pending article never displays old text, and a stored Japanese summary is readable', () => {
  const summaryLong = JSON.stringify({ summary_long: '要約です。' });
  const item = { ...article, summaryLong };
  expect(normaliseClusterSummary({ ...item, detailStatus: 'pending' }).summaryLong).toBe('');
  expect(normaliseClusterSummary({ ...item, detailStatus: 'ready' }).summaryLong).toBe('要約です。');
});
