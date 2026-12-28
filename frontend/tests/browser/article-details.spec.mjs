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
async function openList(page, items, onDetail, onList) {
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname === '/api/clusters') {
      if (onList) return onList(route, url);
      return route.fulfill({ json: { clusters: items } });
    }
    const item = items.find((entry) => url.pathname === '/api/cluster/' + entry.id + '/detail');
    if (item) return onDetail(route, item);
    if (url.pathname === '/' || url.pathname.startsWith('/_next/') || url.pathname === '/icon.svg') {
      return route.fulfill({ path: path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname) });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto(site);
}

async function openArticle(page, changes, onDetail) {
  await openList(page, [{ ...article, ...changes }], onDetail);
  await page.getByText(title, { exact: true }).click();
  return page.locator('article');
}

function setHidden(page, hidden) {
  return page.evaluate((value) => {
    Object.defineProperty(document, 'hidden', { value, configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
}

test('total counts each article once across sources, regions and dates', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-01-04T04:00:00Z'));
  const nhk = { id: 'nhk-news', name: 'NHK', articleUrl: original };
  const shared = { ...article, createdAt: '2026-01-04T02:00:00Z', sources: [...article.sources, nhk] };
  const other = { ...article, id: 'other', createdAt: shared.createdAt, headlineJa: '別の記事' };
  const yesterday = { ...other, id: 'older', createdAt: '2026-01-03T03:00:00Z' };
  await openList(page, [shared, other, yesterday]);
  const total = page.getByRole('status', { name: '表示中の記事数' });
  await expect(page.getByText(title, { exact: true })).toHaveCount(2);
  await expect(total).toHaveText('合計 2 件');
  await page.getByRole('button', { name: '国内' }).click();
  await expect(total).toHaveText('合計 1 件');
  await page.getByRole('button', { name: '昨日' }).click();
  await expect(total).toHaveText('合計 0 件');
  await expect(page.getByText('昨日の記事はありません。')).toBeVisible();
  await page.getByRole('button', { name: 'すべて' }).click();
  await expect(total).toHaveText('合計 1 件');
  await page.getByRole('button', { name: '取得順' }).click();
  await expect(total).toHaveText('合計 3 件');
});

test('local midnight moves articles to yesterday before the next fetch', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-01-04T14:59:30Z') });
  const item = { ...article, createdAt: '2026-01-04T14:00:00Z' };
  let calls = 0;
  await openList(page, [item], null, (route) => {
    calls++;
    return route.fulfill({ json: { clusters: [item] } });
  });
  await expect(page.getByText(title)).toBeVisible();
  await page.clock.fastForward(31000);
  await expect(page.getByText('今日の記事はありません。')).toBeVisible();
  await expect(page.getByLabel('表示中の記事数')).toHaveText('合計 0 件');
  await page.getByRole('button', { name: '昨日', exact: true }).click();
  await expect(page.getByLabel('表示中の記事数')).toHaveText('合計 1 件');
  await expect(page.getByText(title)).toBeVisible();
  expect(calls).toBe(1);
});

test('auto refresh preserves the filter, open summary and last good list after an error', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-01-04T04:00:00Z') });
  const item = { ...article, createdAt: '2026-01-04T00:00:00Z', updatedAt: '2026-01-04T00:00:00Z',
    sources: [{ id: 'africanews', name: 'Africanews', url: original }] };
  const next = { ...item, id: 'new', createdAt: '2026-01-04T04:01:00Z', headlineJa: '更新後の記事' };
  const another = { ...article, headlineJa: '別の地域', id: 'other', createdAt: item.createdAt };
  let calls = 0;
  const complete = { ...item, detailStatus: 'ready', updatedAt: '2026-01-04T04:00:30Z', summaryLong: '生成結果です。' };
  await openList(page, [item], (route) => route.fulfill({ json: { cluster: complete } }), (route, url) => {
    expect(url.searchParams.get('view')).toBe('compact');
    calls++;
    if (calls === 2) return route.fulfill({ status: 503 });
    return route.fulfill({ json: { clusters: calls === 1 ? [item] : [item, next, another] } });
  });
  await page.getByRole('button', { name: 'アフリカ' }).click();
  await page.getByText(title, { exact: true }).click();
  await page.getByRole('button', { name: '要約を生成' }).click();
  await expect(page.getByText('生成結果です。')).toBeVisible();
  await page.clock.fastForward(301000);
  await expect(page.getByText(/前回の一覧/)).toBeAttached();
  await expect(page.getByText('生成結果です。')).toBeVisible();
  await page.clock.fastForward(301000);
  await expect(page.getByText('更新後の記事')).toBeAttached();
  await expect(page.getByText('生成結果です。')).toBeVisible();
  await page.getByRole('button', { name: '閉じる' }).click();
  await expect(page.locator('li button .font-semibold')).toHaveText(['更新後の記事', title]);
  await expect(page.getByLabel('表示中の記事数')).toHaveText('合計 2 件');
  await expect(page.getByText(/前回の一覧/)).toHaveCount(0);
  expect(calls).toBe(3);
});

test('background tab waits until visible and refreshes once on return', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-01-04T04:00:00Z') });
  const item = { ...article, createdAt: '2026-01-04T00:00:00Z' };
  let calls = 0;
  await openList(page, [item], null, (route) => {
    calls++;
    return route.fulfill({ json: { clusters: [{ ...item, headlineJa: title + calls }] } });
  });
  await expect(page.getByText(title + '1')).toBeVisible();
  await setHidden(page, true);
  await page.clock.fastForward(900000);
  expect(calls).toBe(1);
  await setHidden(page, false);
  await setHidden(page, false);
  await expect(page.getByText(title + '2')).toBeVisible();
  expect(calls).toBe(2);
});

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

test('hide headline-only entries and keep collection order after generation and reload', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-01-04T04:00:00Z'));
  const older = { ...article, createdAt: '2026-01-04T00:00:00Z', updatedAt: '2026-01-04T00:00:00Z' };
  const newer = { ...older, headlineJa: '新着記事', id: 'b', createdAt: '2026-01-04T02:00:00Z' };
  const sameTime = { ...older, headlineJa: '同時取得', id: 'a' };
  const yesterday = { ...older, headlineJa: '前日の記事', id: 'c', createdAt: '2026-01-03T05:00:00Z' };
  const hidden = { ...newer, id: 'd', headlineJa: '非表示の記事', bodySource: 'headline_only' };
  await openList(page, [older, hidden, yesterday, sameTime, newer], (route) => {
    Object.assign(older, {
      detailStatus: 'ready', summaryLong: 'テスト用の要約です。',
      detailRequestedAt: '2026-01-04T03:00:00Z', updatedAt: '2026-01-04T03:00:10Z',
    });
    return route.fulfill({ json: { cluster: older } });
  });
  const titles = page.locator('li button .font-semibold');
  const expected = ['新着記事', '同時取得', title];
  await expect(page.getByRole('button', { name: '今日', exact: true })).toBeVisible();
  await expect(titles).toHaveText(expected);
  await page.getByText(title, { exact: true }).click();
  await page.getByRole('button', { name: '要約を生成' }).click();
  await expect(page.getByText('テスト用の要約です。')).toBeVisible();
  await page.getByRole('button', { name: '閉じる' }).click();
  await expect(titles).toHaveText(expected);
  await page.reload();
  await expect(page.getByText('要約済み')).toBeVisible();
  await expect(titles).toHaveText(expected);
  await page.getByRole('button', { name: '昨日', exact: true }).click();
  await expect(titles).toHaveText(['前日の記事']);
  await page.getByRole('button', { name: '取得順' }).click();
  await expect(titles).toHaveText([...expected, '前日の記事']);
  await expect(page.getByText('4 件')).toBeVisible();
});

test('RSS summary finishes on the list after closing the dialog', async ({ page }) => {
  let polls = 0;
  const dialog = await openArticle(page, { bodySource: 'rss' }, (route, item) => {
    if (route.request().method() === 'POST') {
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    polls++;
    return route.fulfill({ json: { cluster: { ...item, detailStatus: 'ready', summaryLong: '抜粋に基づく要約です。' } } });
  });
  await expect(dialog.getByText(/RSS/)).toHaveCount(0);
  await dialog.getByRole('button', { name: '要約を生成' }).click();
  await dialog.getByRole('button', { name: '閉じる' }).click();
  await expect(page.getByText('要約済み')).toBeVisible();
  expect(polls).toBe(1);
  await page.getByText(title, { exact: true }).click();
  await expect(dialog.getByText('抜粋に基づく要約です。')).toBeVisible();
  await expect(dialog.getByText(/RSS/)).toHaveCount(0);
});

test('reload after completion reconciles a stale list without another POST', async ({ page }) => {
  let posts = 0;
  let reads = 0;
  const dialog = await openArticle(page, {}, (route, item) => {
    if (route.request().method() === 'POST') {
      posts++;
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    reads++;
    return route.fulfill({ json: { cluster: { ...item, detailStatus: 'ready', summaryLong: '保存済みの要約です。' } } });
  });
  await dialog.getByRole('button', { name: '要約を生成' }).click();
  await expect(dialog.getByText('保存済みの要約です。')).toBeVisible();
  // The list still returns the original partial record, as on a CloudFront hit.
  await page.reload();
  await expect(page.getByText('要約済み')).toBeVisible();
  await page.getByText(title, { exact: true }).click();
  await expect(dialog.getByText('保存済みの要約です。')).toBeVisible();
  await expect(dialog.getByRole('button', { name: '要約を生成' })).toHaveCount(0);
  expect(posts).toBe(1);
  expect(reads).toBe(2);
});

test('reload during generation follows the original request even if the list is behind', async ({ page }) => {
  let posts = 0;
  let reads = 0;
  const dialog = await openArticle(page, {}, (route, item) => {
    if (route.request().method() === 'POST') {
      posts++;
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    reads++;
    const result = reads === 1 ? { detailStatus: 'pending' }
      : { detailStatus: 'ready', summaryLong: '処理が完了しました。' };
    return route.fulfill({ json: { cluster: { ...item, ...result } } });
  });
  const accepted = page.waitForResponse((response) => response.status() === 202);
  await dialog.getByRole('button', { name: '要約を生成' }).click();
  await accepted;
  await page.reload();
  await expect(page.getByText('生成中…', { exact: true })).toBeVisible();
  await expect(page.getByText('要約済み')).toBeVisible({ timeout: 8500 });
  expect(posts).toBe(1);
  expect(reads).toBe(2);
});

test('two closed dialogs finish independently, including failure, without browser storage', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, 'sessionStorage', { get() { throw new Error('blocked'); } });
  });
  const other = { ...article, id: 'b', headlineJa: '次の記事' };
  const posts = [];
  await openList(page, [article, other], (route, item) => {
    if (route.request().method() === 'POST') {
      posts.push(item.id);
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    const result = item.id === other.id ? { detailStatus: 'failed', detailFailureReason: 'daily_limit' }
      : { detailStatus: 'ready', summaryLong: '記事の要約です。' };
    return route.fulfill({ json: { cluster: { ...item, ...result } } });
  });
  for (const item of [article, other]) {
    await page.getByText(item.headlineJa, { exact: true }).click();
    await page.getByRole('button', { name: '要約を生成' }).click();
    await page.getByRole('button', { name: '閉じる' }).click();
  }
  await expect(page.getByText('要約済み')).toBeVisible();
  await expect(page.getByText('生成失敗')).toBeVisible();
  expect(posts).toEqual([article.id, other.id]);
});

test('closing before POST acknowledgement and hiding the tab pauses checks until return', async ({ page }) => {
  await page.clock.install();
  let release;
  const waiting = new Promise((resolve) => { release = resolve; });
  let reads = 0;
  const dialog = await openArticle(page, {}, async (route, item) => {
    if (route.request().method() === 'POST') {
      await waiting;
      return route.fulfill({ status: 202, json: { cluster: { ...item, detailStatus: 'pending' } } });
    }
    reads++;
    return route.fulfill({ json: { cluster: { ...item, detailStatus: 'ready', summaryLong: '確認を再開しました。' } } });
  });
  const accepted = page.waitForResponse((response) => response.status() === 202);
  await dialog.getByRole('button', { name: '要約を生成' }).click();
  await dialog.getByRole('button', { name: '閉じる' }).click();
  await setHidden(page, true);
  release();
  await accepted;
  await page.clock.fastForward(60000);
  expect(reads).toBe(0);
  await setHidden(page, false);
  await expect(page.getByText('要約済み')).toBeVisible();
  expect(reads).toBe(1);
});

test('publication and collection times remain distinct', async ({ page }) => {
  const publishedAt = '2026-01-03T23:45:00Z';
  const dialog = await openArticle(page, { publishedAt }, route => route.abort());
  const listTime = page.locator('li button time').first();
  await expect(listTime).toHaveText(/^2026\/1\/4 8:45/);
  await expect(dialog.getByText(/公開 2026\/1\/4 8:45/)).toBeVisible();
  await expect(dialog.getByText(/^取得 /)).toBeVisible();
  await expect(dialog.locator('time').first()).toHaveAttribute('datetime', publishedAt);
});

test('undated feeds show the collection time without inventing a publication date', async ({ page }) => {
  const dialog = await openArticle(page, {}, route => route.abort());
  await expect(dialog.getByText('公開日時不明')).toBeVisible();
  await expect(dialog.getByText(/^取得 /)).toBeVisible();
});
