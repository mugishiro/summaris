import 'server-only';
import sources from '../../sources.json';

type SourceMetadata = {
  id: string;
  name: string;
  url: string;
  feedUrl?: string;
  defaultTopics: string[];
};

const SOURCE_CATALOG = new Map<string, SourceMetadata>();
for (const { id, name, url, feed_url, default_topics } of sources) {
  SOURCE_CATALOG.set(id, { id, name, url, feedUrl: feed_url, defaultTopics: default_topics });
}

export function getSourceMetadata(sourceId: string) {
  const meta = SOURCE_CATALOG.get(sourceId);
  if (meta) {
    return meta;
  }
  return {
    id: sourceId,
    name: sourceId.replace(/[-_]/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase()),
    url: '',
    feedUrl: undefined,
    defaultTopics: ['general']
  };
}
