import { ClusterDirectory } from '../components/cluster-directory';
import { fetchClusterSummaries } from '../lib/api-client';

export const dynamic = 'force-dynamic';

export default async function HomePage() {
  const clusters = await fetchClusterSummaries();

  return (
    <>
      {process.env.NODE_ENV === 'development' && (
        <p className="mb-5 text-sm text-slate-500">ローカル開発用のサンプル記事です。要約もサンプルを表示します。</p>
      )}
      <ClusterDirectory clusters={clusters} />
    </>
  );
}
