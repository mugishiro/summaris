import { expect, test } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const site = 'https://news.test';
const dist = fileURLToPath(new URL('../../../dist/frontend/', import.meta.url));
const title = 'テスト記事の見出し';
const original = 'https://example.com/world';
const article = {
  id: 'bbc-world-' + 'a'.repeat(32),
  headline: 'A test article',
  headlineJa: title,
  sources: [{ id: 'bbc-world', name: 'BBC', articleUrl: original }],
  topics: [], importance: 'medium', summaryLong: '',
  createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(),
  detailStatus: 'partial', bodySource: 'article',
};

test.use({ timezoneId: 'Asia/Tokyo', viewport: { width: 375, height: 740 } });

// Run the deployed static export with every API request intercepted locally.
async function openArticle(page, changes, onDetail) {
  const item = { ...article, ...changes };
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname === '/api/clusters') {
      return route.fulfill({ json: { clusters: [item] } });
    }
    if (url.pathname === '/api/cluster/' + item.id + '/detail') {
      return onDetail(route, item);
    }
    if (url.pathname === '/' || url.pathname.startsWith('/_next/') || url.pathname === '/icon.svg') {
      return route.fulfill({ path: path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname) });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto(site);
  await page.getByText(title, { exact: true }).click();
  return page.locator('article');
}

test('expired while pending after reload preserves the article and list', async ({ page }) => {
  const dialog = await openArticle(page, { detailStatus: 'pending' }, (route) =>
    route.fulfill({ status: 404, json: { message: 'Cluster not found' } }));
  await expect(dialog.getByText('この記事の掲載期間は終了しました。')).toBeVisible();
  await expect(dialog.getByRole('heading', { name: title })).toBeVisible();
  await expect(dialog.getByRole('link')).toHaveAttribute('href', original);
  await dialog.getByRole('button', { name: '閉じる' }).click();
  await expect(page.getByText(title, { exact: true })).toBeVisible();
});

test('polling timeout after reload keeps the title and allows retry', async ({ page }) => {
  // Accelerate just the polling backoff. Keep fetch deadlines and rendering intact.
  await page.addInitScript(() => {
    const schedule = window.setTimeout.bind(window);
    window.setTimeout = (fn, ms, ...args) =>
      schedule(fn, [1000, 2000, 4000, 8000, 10000].includes(ms) ? 10 : ms, ...args);
  });
  let polls = 0;
  const dialog = await openArticle(page, { detailStatus: 'pending' }, (route, item) => {
    if (route.request().method() === 'POST') {
      return route.fulfill({ json: { cluster: { ...item, detailStatus: 'ready', summaryLong: '生成済みの要約です。' } } });
    }
    polls++;
    return route.fulfill({ json: { cluster: item } });
  });
  await expect(dialog.getByText(/処理に時間がかかっています/)).toBeVisible({ timeout: 15000 });
  expect(polls).toBe(25);
  await expect(dialog.getByRole('heading', { name: title })).toBeVisible();
  await dialog.getByRole('button', { name: '再試行' }).click();
  await expect(dialog.getByText('生成済みの要約です。')).toBeVisible();
});

test('headline-only articles link to the publisher without a generation request', async ({ page }) => {
  let requests = 0;
  const dialog = await openArticle(page, { bodySource: 'headline_only' }, (route) => {
    requests++;
    return route.abort();
  });
  await expect(dialog.getByRole('link', { name: '元記事を読む' })).toHaveAttribute('href', original);
  await expect(dialog.getByRole('button', { name: /要約を生成|再試行/ })).toHaveCount(0);
  expect(requests).toBe(0);
});

test('RSS excerpt stays labelled during generation and after reopening', async ({ page }) => {
  let polls = 0;
  const dialog = await openArticle(page, { bodySource: 'rss' }, (route, item) => {
    if (route.request().method() === 'POST') {
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    polls++;
    return route.fulfill({ json: { cluster: { ...item, detailStatus: 'ready', summaryLong: '抜粋に基づく要約です。' } } });
  });
  await expect(dialog.getByText(/RSSの抜粋/)).toBeVisible();
  await dialog.getByRole('button', { name: '要約を生成' }).click();
  await dialog.getByRole('button', { name: '閉じる' }).click();
  await page.waitForTimeout(1200);
  expect(polls).toBe(0);
  await page.getByText(title, { exact: true }).click();
  await expect(dialog.getByText('抜粋に基づく要約です。')).toBeVisible();
  await expect(dialog.getByText(/RSSの抜粋/)).toBeVisible();
});

test('publication and collection times remain distinct', async ({ page }) => {
  const publishedAt = '2026-01-03T23:45:00Z';
  const dialog = await openArticle(page, { publishedAt }, route => route.abort());
  await expect(dialog.getByText(/公開 2026\/1\/4 8:45/)).toBeVisible();
  await expect(dialog.getByText(/^取得 /)).toBeVisible();
  await expect(dialog.locator('time').first()).toHaveAttribute('datetime', publishedAt);
});

test('undated feeds show the collection time without inventing a publication date', async ({ page }) => {
  const dialog = await openArticle(page, {}, route => route.abort());
  await expect(dialog.getByText('公開日時不明')).toBeVisible();
  await expect(dialog.getByText(/^取得 /)).toBeVisible();
});
