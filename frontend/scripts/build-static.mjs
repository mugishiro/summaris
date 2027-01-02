import { cp, mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const root = path.dirname(frontend);
await mkdir(path.join(root, 'build'), { recursive: true });
const temp = await mkdtemp(path.join(root, 'build', 'static-frontend-'));
const staging = path.join(temp, 'frontend');
try {
  await cp(path.join(root, 'sources.json'), path.join(temp, 'sources.json'));
  await cp(frontend, staging, {
    recursive: true,
    filter: (source) => !['node_modules', '.next', 'out', 'coverage'].includes(path.basename(source))
      && !path.basename(source).startsWith('.env'),
  });
  await symlink(path.join(frontend, 'node_modules'), path.join(staging, 'node_modules'), 'dir');
  await rm(path.join(staging, 'app', 'api'), { recursive: true });
  await rm(path.join(staging, 'app', 'cluster'), { recursive: true });
  await writeFile(path.join(staging, 'app', 'page.tsx'),
    "export { StaticNewsPage as default } from '../components/static-news-page';\n");
  await writeFile(path.join(staging, 'next.config.js'),
    "module.exports = { output: 'export', images: { unoptimized: true } };\n");
  const result = spawnSync(process.execPath, [path.join(frontend, 'node_modules/next/dist/bin/next'), 'build', staging], {
    stdio: 'inherit',
    env: { ...process.env, NEXT_PUBLIC_API_BASE_URL: '/api', NEWS_API_BASE_URL: '' },
  });
  if (result.status !== 0) throw new Error(`Static build failed (${result.status})`);
  const output = path.join(root, 'dist', 'frontend');
  await rm(output, { recursive: true, force: true });
  await cp(path.join(staging, 'out'), output, { recursive: true });
  console.log(`Static site built in ${output}`);
} finally {
  await rm(temp, { recursive: true, force: true });
}
