import sources from '../../sources.json';
import { compareByAcquisition, getRegistrationTimestamp } from './cluster-helpers';
import type { ClusterSummary } from './types';

export type ViewMode = 'today' | 'yesterday' | 'latest';

type ViewOption = {
  label: string;
  key: ViewMode;
};

export type SourceCategory = 'all' | 'domestic' | 'europe' | 'middle-east' | 'asia' | 'africa';

type SourceCategoryOption = {
  key: SourceCategory;
  label: string;
};

export const SOURCE_CATEGORY_OPTIONS: SourceCategoryOption[] = [
  { key: 'all', label: 'すべて' },
  { key: 'domestic', label: '国内' },
  { key: 'europe', label: '欧州' },
  { key: 'middle-east', label: '中東' },
  { key: 'asia', label: 'アジア' },
  { key: 'africa', label: 'アフリカ' }
];

export const VIEW_OPTIONS: ViewOption[] = [
  { label: '今日', key: 'today' },
  { label: '昨日', key: 'yesterday' },
  { label: '取得順', key: 'latest' }
];

const regions = new Map<string, string>(sources.map((source) => [source.id, source.region]));

export function inRegion(article: ClusterSummary, region: SourceCategory) {
  return region === 'all' || article.sources.some((source) => regions.get(source.id) === region);
}

export function articlesForDay(articles: ClusterSummary[], view: ViewMode, today: number) {
  const sorted = [...articles].sort(compareByAcquisition);
  if (view === 'latest') return sorted;
  // Group articles by collection time in the reader's local time zone.
  const day = new Date(today);
  if (view === 'yesterday') day.setDate(day.getDate() - 1);
  const start = day.getTime();
  const end = day.setDate(day.getDate() + 1);
  return sorted.filter((article) => {
    const acquired = getRegistrationTimestamp(article);
    return article.sources.length > 0 && start <= acquired && acquired < end;
  });
}
