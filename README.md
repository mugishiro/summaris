# World News Digest
This web service periodically collects articles from major global news sites and displays them. Readers can request Japanese summaries when article text or a feed excerpt is available.

## 記事が画面に届くまでのコードを読む

1. [Dispatcher の dispatch_feed](backend/lambdas/dispatcher/handler.py) から始めます。
   [read_feed](backend/lambdas/dispatcher/feed.py) が今回の RSS を取得し、
   [load_deferred](backend/shared/backlog.py) が前回の保留記事を古い順に読みます。
2. [articles.py](backend/lambdas/dispatcher/articles.py) の `collect_candidates` が保留記事と RSS をまとめ、
   `select_articles` が保存済みの記事と照合して今回送る分と次回に回す分を決めます。
   どちらも AWS に接続しないので、[テスト](backend/tests/test_dispatcher.py) で入出力を確認できます。
3. Dispatcher の `enqueue` が記事を1件ずつ SQS に送り、[Queue Worker の _ingest](backend/lambdas/queue_worker/handler.py) が受け取ります。
   [collect](backend/services/collector.py) が本文を取得し、[store_article](backend/services/postprocess.py) が保存します。
4. [Content API の handle](backend/lambdas/content_api/handler.py) で一覧取得と要約リクエストに分かれます。
   一覧の表示項目は [presentation.py](backend/lambdas/content_api/presentation.py)、
   要約生成は [Summarizer の handle](backend/lambdas/summarizer/handler.py) で確認できます。
5. 画面は [ClusterDirectory](frontend/components/cluster-directory.tsx) が入口です。
   [日付と地域の絞り込み](frontend/lib/article-filters.ts)、[一覧](frontend/components/article-list.tsx)、
   [記事の詳細](frontend/components/article-dialog.tsx) を分けています。

例えば、保留が A、今回の RSS が A・B・C、送信上限が2件で、どの記事も未保存とします。
`collect_candidates` は A を先頭に残して A・B・C の3件を返します。
`select_articles` の結果は `selected = [A, B]`、`overflow = [C]` です。
C を保留に保存してから A と B を送り、送信に成功したら A の保留記録を削除します。

媒体名・地域・RSS の対応は [sources.json](sources.json) で共有しています。
定期実行の対象と上限は [Terraform の scheduler_sources](infra/terraform/stacks/pipeline/prod.example.tfvars) で指定します。
[The Times of India の補助 RSS](backend/lambdas/dispatcher/times_of_india.py) は抜粋を補うために使います。
補助 RSS だけに載った記事を新規登録することはありません。

## ローカルで開発する

Node.js 22 を使い、リポジトリのルートから実行します。初回と依存関係を更新したときに `npm ci` が必要です。

```bash
npm ci --prefix frontend
npm run dev --prefix frontend
```

[localhost:3000](http://localhost:3000) にサンプル記事が表示されます。
「取得順」でコメ価格の記事を開き「要約を生成」を押すと、生成中の表示を経てサンプル要約が表示されます。
開発サーバーを再起動すると初期状態に戻ります。`next dev` は既存の `.env.local` に本番の
API やテーブルが設定されていても、記事の一覧・詳細・要約にローカルデータだけを使います。
AWS の開発用環境は不要です。実際の公開用ビルドは `npm run build:static --prefix frontend` で確認できます。

## テストと本番配信

1. 作業ブランチへの push と `main` 向けの Pull Request で、自動テストとシークレット検査が走ります。
   この段階では本番は変わりません。
2. **`main` へのマージまたは直接 push が本番配信の開始条件です。** 対象コミットの
   **CI** と **secret-scan** が両方成功すると、
   [Deploy production](https://github.com/mugishiro/summaris/actions/workflows/deploy.yml) が自動で動きます。
3. 配信前に AWS への接続、配信ファイル、一覧 API を読み取り専用で確認します。
   最新の `main` と検査済みのコミットが一致する場合に、変更のある Lambda のコード、
   静的サイトの順に配信し、公開ページと一覧 API を確認します。追加の承認操作はありません。

Terraform の自動実行は書式と構成の検証までです。インフラは管理者が手動で反映します。
新しいリソースや環境変数をアプリが必要とする場合は、互換性のあるインフラ変更を先に反映してください。

自動配信にはリポジトリの [Actions secrets](https://github.com/mugishiro/summaris/settings/secrets/actions)
に `AWS_ACCOUNT_ID` を登録します。値は本番の12桁のアカウント ID です。
同名の Actions variable も利用できます。認証には GitHub OIDC を使い、AWS アクセスキーは保存しません。

### 接続確認と手動での再配信

**Deploy production** の **Run workflow** から `main` と対象を選びます。
未登録のアカウント ID を手動で指定しても、その回だけ有効です。入力欄には秘密情報を入れないでください。

| 選択肢 | 実行内容 |
| --- | --- |
| `check` | 認証、配信先、成果物、Lambda の差分、一覧 API を確認。書き込みなし |
| `frontend` | 静的サイトを S3 へ配信し、CloudFront 更新後の HTML と一覧 API を確認 |
| `backend` | 5つの Lambda のうち ZIP が異なるものだけを更新し、コードの一致と一覧 API を確認 |
| `all` | Lambda、静的サイトの順で両方を配信 |

古いコミット、検査失敗、期限切れの成果物は配信できません。CI の成果物は7日間保存されます。
期限切れの場合は、最新の `main` push の CI で **Re-run all jobs** を実行すると、成功後に自動配信されます。
途中で失敗した場合はログで更新済みの範囲を確認してください。自動ロールバックはありません。
修正または revert を `main` に反映してテスト後に再配信できます。

### AWS 管理者向け

このリポジトリの本番では `prod.tfvars` で `enable_github_deploy = true` を設定し、
Terraform が OIDC プロバイダーと配信専用ロールを管理します。同じ AWS アカウントに GitHub の
プロバイダーが既にある場合、**初回構築時**にその ARN を `github_oidc_provider_arn` に指定します。
信頼先をこのリポジトリの ID と `main` の `release.yml` に限定しています。
他のリポジトリやアカウントで使う際は既定の無効設定を維持してください。

有効時は Terraform が関数の初回作成と設定変更を担当し、以降のコード更新は上記の配信処理が担当します。
インフラの変更は従来どおりローカルで Terraform の全体プランを確認して反映します。
既存環境の `prod.tfvars` をサンプルで上書きしないでください。以下は新規構築向けの手順です。

## Low-cost public deployment

The production example uses a private S3 bucket and CloudFront's HTTPS domain for the frontend. It does not require Amplify, GitHub authentication, a custom domain, or Cloudflare credentials. Each source is polled every six hours. Foreign-language headlines are translated into Japanese with Amazon Nova Lite on Amazon Bedrock during ingestion and saved with the original title. Unchanged headlines reuse the saved translation. Translation attempts are capped at 700 per UTC day independently of summaries. Oversized inputs and unfinished model responses are rejected. Japanese summaries use Amazon Nova Micro only when requested and are cached for up to 48 hours, until the article expires. Summary generation attempts are capped at 100 per UTC day across the site (resets at 09:00 Japan time). AWS usage charges still apply.

```bash
# From the repository root
python3 -m pip install -r backend/requirements-dev.txt
python3 backend/package_lambdas.py
python3 -m pytest backend/tests -q
npm ci --prefix frontend
npm run typecheck --prefix frontend
npm test --prefix frontend
npm run build:static --prefix frontend
(cd frontend && npx playwright install --only-shell chromium)
npm run test:browser --prefix frontend

cd infra/terraform/stacks/pipeline
cp prod.example.tfvars prod.tfvars
# Set aws_account_id in prod.tfvars to your AWS account ID.
terraform init
terraform workspace select -or-create prod
terraform plan -var-file=prod.tfvars -out=prod.tfplan
terraform apply prod.tfplan

bucket="$(terraform output -raw static_frontend_bucket)"
aws s3 sync ../../../../dist/frontend/_next/ "s3://$bucket/_next/" \
  --cache-control "public,max-age=31536000,immutable"
aws s3 sync ../../../../dist/frontend/ "s3://$bucket/" --exclude "_next/*" \
  --cache-control "public,max-age=0,must-revalidate"
aws cloudfront create-invalidation \
  --distribution-id "$(terraform output -raw static_frontend_distribution_id)" \
  --paths '/*'
terraform output -raw static_frontend_url

# After the first scheduled ingestion completes, run the API integration tests.
TEST_CONTENT_API_URL="$(terraform output -raw content_api_url)" \
  npm test --prefix ../../../../frontend
```

For an existing table, set `enable_article_index_reads = false` for the first
deployment. This creates the index and enables writes while keeping the old
list available. From the repository root, run the following commands. The
second one adds only missing index keys, then checks all public IDs and their
order against the table. Enable index reads and reapply Terraform once they match.
Repeat the read-only check after deployment to catch articles written by
in-flight jobs. New schedules wait for the queue worker update.
New, empty tables can use the example settings from the start.

```bash
table="$(terraform -chdir=infra/terraform/stacks/pipeline output -raw summary_table_name)"
python3 backend/tools/backfill_article_index.py --table "$table"
python3 backend/tools/backfill_article_index.py --table "$table" --apply
```

To translate existing headlines after enabling translation, run the bounded backfill (omit `--apply` for a dry run):

```bash
python3 backend/tools/backfill_titles.py \
  --table "$(terraform -chdir=infra/terraform/stacks/pipeline output -raw summary_table_name)" \
  --usage-table "$(terraform -chdir=infra/terraform/stacks/pipeline output -raw source_status_table_name)" \
  --apply
```

The backfill uses the same daily translation budget as ingestion. It changes only translated-title fields, preserving summaries, article order and expiry. Failed translations retain the original headline; an article summary is never substituted for its title.

Keep the production Terraform state and configuration backed up securely; state files and credentials are intentionally ignored by Git. Do not reuse a saved plan after rebuilding Lambda ZIPs; generate a new plan so the package hashes match the deployed code. The standard `npm run build` still builds the SSR app, while `build:static` builds an isolated copy and writes the deployable site to `dist/frontend`.

GitHub Actions runs backend tests with test credentials, mocked API client tests, a TypeScript check including tests, a static frontend build, Playwright tests of that export, and Terraform format/validation checks. Browser tests intercept all network requests locally. Set `TEST_CONTENT_API_URL` explicitly to run the additional live API integration tests shown above.

## Sources (Polling Interval)
- BBC World News (every 6 hours)
- [NHK News](https://news.web.nhk/n-data/conf/na/rss/cat0.xml) (every 6 hours)
- Al Jazeera English (every 6 hours)
- Deutsche Welle (every 6 hours)
- EL PAIS (every 6 hours)
- The Straits Times (every 6 hours)
- The Times of India (every 6 hours, up to 50 articles)
- [Africanews](https://www.africanews.com/feed/rss) (every 6 hours, up to 10 articles)
- [AllAfrica Latest](https://allafrica.com/tools/headlines/rdf/latest/headlines.rdf) (every 6 hours)

## Architecture

### Scheduled ingestion

EventBridge Scheduler invokes the Dispatcher Lambda directly every six hours
for each source. The schedule sends the source, feed URL and any per-feed
settings as the Lambda event. Scheduler retries delivery failures. Once Lambda
accepts an event, it retries function errors up to twice, waiting about one
minute and then two minutes. Dispatcher uses conditional GET with ETag
and Last-Modified when available, with an unconditional refresh after 24 hours.
It parses RSS, RDF and Atom, normalizes links, checks IDs in DynamoDB batches
and enqueues up to 20 articles per source per run by default. A source can
override this with `settings.max_new_items` (an integer from 1 to 50). The
Times of India uses 50 to accommodate its larger feed. Overflow goes into the
source status table under `DEFERRED#<article-id>`, including the feed excerpt.
The next run considers older pending batches first, including on a 304 or
an empty feed. It removes a temporary record after SQS accepts the article
or a consistent read confirms it is stored. Entries expire 48 hours after
publication, or after first deferral for undated entries. An ongoing arrival
rate above the source's limit can still leave articles unprocessed at expiry.
HTTP and XML failures are retried.

SQS delivers one article per invocation of Queue Worker. The worker package
includes collector and postprocess as local Python modules. It fetches article
text, uses the feed excerpt when needed, archives available text in S3, translates
the headline and saves article data in DynamoDB. When neither a body nor a
usable excerpt is available, the worker keeps private metadata for deduplication.
An image or a copy of the headline does not count as an excerpt. The dispatcher
also checks the Times of India publisher's India, World and Most Recent feeds
for matching URLs. It caches their excerpts by the publisher's numeric story ID
for up to 24 hours so Top Stories can use text published in an earlier cycle.
Section feeds cannot add stories by themselves. The worker still attempts to
read each new article page. A later excerpt can make a hidden article available after
it is archived, preserving the original collection time and expiry. Transient failures
are retried through SQS. Invalid messages fail and eventually reach the DLQ.
Before fetching or translating, the worker conditionally claims the article
in the source status table. The 255-second claim outlasts the worker timeout
(240 seconds) and expires before the next normal SQS delivery (300 seconds).
An overlapping delivery can retry until the article is stored. A crash after
translation and before saving can still require another translation.
The scheduled flow invokes Dispatcher and Queue Worker. The other three
deployed functions serve the Content API, generate summaries and monitor
the pipeline. Feed checks run inside Dispatcher. Queue Worker accepts only
ingestion records from SQS. It never invokes another Lambda. Both Queue
Worker and Summarizer package the collector and persistence helpers.

### Reading and generating summaries

CloudFront serves the static Next.js 15 export from S3. The entry point is
`frontend/components/static-news-page.tsx`. CloudFront rewrites
`/api/cluster/{id}/detail` to `/clusters/{id}/summaries` on API Gateway.
The Content API queries the sparse `public-by-acquisition` DynamoDB index
for lists and uses GetItem for individual articles. The index orders public
records by inverted acquisition second and ascending ID. Expired entries
do not count towards the requested limit. A full list reads all visible rows.
The optional SSR adapter can use the same index via `NEWS_ARTICLE_INDEX_NAME`.
Successful GET requests to `/api/clusters` are cached at CloudFront for up
to 30 seconds, separated by `limit` and `view`. The static site requests
`view=compact` to omit empty fields and duplicate titles and URLs.
It refreshes every five minutes while visible, catches up on return and
keeps the last good list on failure. Day filters roll over at local midnight.
Detail GETs and generation POSTs bypass this cache. The day filters group by
collection date. All lists use descending collection time with article ID as
the tie-breaker, including after summary generation. The list shows publication
time when available and falls back to a labelled collection time. The article
view distinguishes both.
IDs contain the source ID and a final URL digest.
The `bodySource` field identifies article text (`article`), a feed excerpt
(`rss`), an unavailable body (`headline_only`) or uncertain legacy data
(`unknown`). NHK uses explicit article text when available and otherwise falls
back to its official feed to avoid including page navigation. Headline-only
records are excluded before applying the list limit and return 404 on detail
requests. The API retains the source type for usable articles.

A POST records a pending attempt with a timestamp and a unique ID. Content
API invokes Summarizer directly with an asynchronous Lambda event and returns
HTTP 202. The existing `workerRequestId` response field holds the invocation
request ID. This path runs independently of the ingestion queue.
The Content API has its own execution role. Its only Lambda invocation
permission targets Summarizer. The ingestion role cannot invoke Summarizer.

Summarizer conditionally sets `detail_started_at` for the current pending
attempt and reads the article in the same DynamoDB operation. Duplicate,
expired and superseded requests stop before calling the model. Summarizer
reads the archived text from S3, falling back to the stored article URL
and feed if necessary. It calls the model, validates the response and saves
the result only if the same attempt still owns the article. A new explicit
attempt clears the start marker. Failures update the same attempt and
unexpected generation failures are published to the alert topic.
Nova must finish normally and return complete JSON with a nonempty
`summary_long` of up to 500 characters. Generating a summary leaves the
original article expiry unchanged. A cached summary is available only while
its article is still published.
Generation failures can be retried after 30 seconds, or at 00:00 UTC for the
daily quota. Summarizer maps `DailySummaryLimitExceeded` to `daily_limit`.
A pending attempt can be replaced after 15 minutes. While the tab is visible,
the browser checks each pending article independently, including after its
dialog closes. Checks use delays of 1, 2, 4, 8 and then 10 seconds, with a
limit of 25 attempts per article. Returning to the tab resumes checks.
The tab remembers recently requested or completed IDs and their two-minute
deadlines in session storage. If a cached list still reports an ungenerated
article after a reload, the browser reads its uncached detail endpoint.
Only a button click can submit a generation request. Summary text stays
out of browser storage.

### Verification and operations

The production example enables `enable_pipeline_monitor`. EventBridge calls
the monitor Lambda every hour at minute 45. It checks the public page and
list API, pending summaries, queue counts and timestamps by source.
Only public records count towards `articles`, `public_count` and the latest
ingestion time. Unexpired records without usable text appear separately in
`hidden_count` and `hidden_by_source`. A stale
feed or ingestion older than 24 hours raises an issue. Undated feeds rely on
ingestion and check times. Check `feeds[source].stale_on_download` in the
report to see whether the newest publication was already over 24 hours old
on the last recent full download of a nonempty feed. An HTTP 304 advances
`checked` without changing `fetched`. Compare `entries`, `enqueued` and
`deferred` before retrying a feed. Two consecutive nonempty raw-queue readings also
raise an issue. The monitor cannot consume messages or invoke Bedrock.

The `dispatcher_dlq` count covers failed feed checks, separately from the
article worker's `dlq` count. Scheduler deliveries that exhaust retries and
failed asynchronous Dispatcher invocations are retained in
`prod-news-dispatcher-dlq` for 14 days. Inspect the scheduler error attributes
or the Lambda invocation record and correlate it with
`/aws/lambda/prod-news-dispatcher` in CloudWatch Logs. These are feed events
and must not be redriven into the article queue. When supplying an external
Dispatcher Lambda, configure its asynchronous failure destination and SQS
send permission separately.

Check `/aws/lambda/prod-news-monitor` in CloudWatch Logs for the latest report
(14-day retention). The monitor stores its last issue list under
`MONITOR / PIPELINE` and publishes changes, recovery and check failures to
the existing alert SNS topic. Logs provide history. Email delivery requires
an explicitly configured and confirmed subscription. The optional dashboard
and metric alarms use the separate `enable_monitoring` setting.

Run `python3 backend/tools/check_pipeline.py` to check current queue sizes,
article status and feed freshness without writing to AWS. A nonzero exit
indicates issues. To inspect failed deliveries, run
`python3 backend/tools/inspect_dlq.py --limit 120 --check-stored`. It receives a bounded
sample, hiding each sampled message for 60 seconds. It never deletes or
redrives messages. The optional storage check deduplicates the IDs of recent
articles and confirms unexpired records with consistent DynamoDB reads.
Check the article ID, publication time and worker logs
before retrying. Do not replay expired articles or permanent access denials.

Run `python3 backend/package_lambdas.py` to build the five active packages.
After changing collector or postprocess, rebuild with
`--only queue_worker --only summarizer`.
Rebuild all packages after modifying shared helpers. Check the production workspace, save a backup of the
Terraform state, and review the complete plan before applying changes.
Publish new static assets before replacing the HTML. Keep older assets available
for cached pages.

## Directories
| Path | Role |
| --- | --- |
| `backend/lambdas/` | Five Lambda entry points, one directory per deployed function |
| `backend/services/` | Article collection and storage shared by Queue Worker and Summarizer |
| `backend/shared/` | Shared feed, URL, translation and storage helpers |
| `backend/tools/` | Pipeline checks, DLQ inspection and headline backfill |
| `frontend/` | Next.js 15 App Router |
| `infra/terraform/` | Terraform stack |

## License
For learning and portfolio use. Please follow the RSS provider and LLM vendor terms, and avoid commercial use. Issues/PRs are welcome.
