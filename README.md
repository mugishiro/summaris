# World News Digest
This web service periodically collects articles from major global news sites and displays them. For each article, you can trigger an on-demand summary, which is generated in Japanese.

## Low-cost public deployment

The production example uses a private S3 bucket and CloudFront's HTTPS domain for the frontend. It does not require Amplify, GitHub authentication, a custom domain, or Cloudflare credentials. Article ingestion does not call a paid model; Japanese summaries use Amazon Nova Micro only when requested and are cached for 12 hours. Generation attempts are capped at 100 per UTC day across the site (resets at 09:00 Japan time). No automatic headline translation is requested during ingestion. AWS usage charges still apply.

```bash
# From the repository root
python3 -m pip install -r backend/requirements-dev.txt
python3 backend/package_lambdas.py
python3 -m pytest backend/tests -q
npm ci --prefix frontend
npm test --prefix frontend
npm run build:static --prefix frontend

cd infra/terraform/stacks/pipeline
cp prod.example.tfvars prod.tfvars
# Set aws_account_id in prod.tfvars to your AWS account ID.
terraform init
terraform workspace select -or-create prod
terraform plan -var-file=prod.tfvars -out=prod.tfplan
terraform apply prod.tfplan

aws s3 sync ../../../../dist/frontend/ "s3://$(terraform output -raw static_frontend_bucket)/" --delete
aws cloudfront create-invalidation \
  --distribution-id "$(terraform output -raw static_frontend_distribution_id)" \
  --paths '/*'
terraform output -raw static_frontend_url

# After the first scheduled ingestion completes, run the API integration tests.
TEST_CONTENT_API_URL="$(terraform output -raw content_api_url)" \
  npm test --prefix ../../../../frontend
```

Keep the production Terraform state and configuration backed up securely; state files and credentials are intentionally ignored by Git. Do not reuse a saved plan after rebuilding Lambda ZIPs; generate a new plan so the package hashes match the deployed code. The standard `npm run build` still builds the SSR app, while `build:static` builds an isolated copy and writes the deployable site to `dist/frontend`.

## Sources (Polling Interval)
- BBC World News (every hour)
- NHK News (every 2 hours)
- Al Jazeera English (every 2 hours)
- Deutsche Welle (every 3 hours)
- EL PAIS (every 3 hours)
- The Straits Times (every 3 hours)
- The Times of India (every 2 hours)
- AllAfrica Latest (every 2 hours)

## Architecture
### backend
```
EventBridge Scheduler
        │
        ▼
Collector Lambda
        │
        ▼
Dispatcher Lambda
        │
        ▼
SQS Raw Queue
        │ (event source)
        ▼
Queue Worker Lambda
        │
        ├─ invokes Collector Lambda (refetch article body)
        │
        ├─ invokes Preprocessor Lambda (noise removal)
        │
        ├─ invokes Summarizer Lambda (LLM summary)
        │
        └─ invokes Postprocess Lambda (store + translate)
        │
        ▼
┌───────────────┴────────────────┐
▼                               ▼
DynamoDB summary table     S3 raw archive
        │
        ▼
Content API Lambda
        │
        ▼
API Gateway HTTP API
        │
        ▼
Next.js Frontend
```
- EventBridge triggers the Collector Lambda per source, compares RSS diffs, and decides whether the item is new
- Dispatcher Lambda enqueues new items to the SQS Raw Queue
- Queue Worker Lambda runs collector → preprocessor → summarizer → postprocess sequentially and writes to DynamoDB/S3
  - collector: fetches article body + metadata and returns a structured payload
  - preprocessor: removes unnecessary parts to reduce noise
  - summarizer: generates Japanese summaries with Cloudflare Workers AI
  - postprocess: stores summaries and translated titles in DynamoDB/S3
- API Gateway HTTP API (backed by Content API Lambda) provides list/detail/summary endpoints
### frontend
- Next.js 14 (Amplify Hosting) renders list and detail pages
- When the summary button is clicked, it requests summary generation via Content API Lambda → Queue Worker Lambda, then polls status every 1.5 seconds until the summarizer completes

## Directories
| Path | Role |
| --- | --- |
| `backend/` | Lambda functions |
| `frontend/` | Next.js 14 App Router |
| `infra/terraform/` | Terraform stack |

## License
For learning and portfolio use. Please follow the RSS provider and LLM vendor terms, and avoid commercial use. Issues/PRs are welcome.

---

# World News Digest (日本語)
世界の主要ニュースサイトから定期的に記事を収集し、表示する Webサービスです。各記事において要約生成ボタンを押すと日本語で要約を生成します。

## コレクション対象 (ポーリング間隔)
- BBC World News（1時間ごと）
- NHK News（2時間ごと）
- Al Jazeera English（2時間ごと）
- Deutsche Welle （3時間ごと）
- EL PAÍS（3時間ごと）
- The Straits Times（3時間ごと）
- The Times of India（2時間ごと）
- AllAfrica Latest（2時間ごと）

## 仕組み
### backend
```
EventBridge Scheduler
        │
        ▼
Collector Lambda
        │
        ▼
Dispatcher Lambda
        │
        ▼
SQS Raw Queue
        │ (event source)
        ▼
Queue Worker Lambda
        │
        ├─ invokes Collector Lambda（本文取得の再実行）
        │
        ├─ invokes Preprocessor Lambda（ノイズ除去）
        │
        ├─ invokes Summarizer Lambda（LLM要約）
        │
        └─ invokes Postprocess Lambda（保存・翻訳）
        │
        ▼
┌───────────────┴────────────────┐
▼                               ▼
DynamoDB summary table     S3 raw archive
        │
        ▼
Content API Lambda
        │
        ▼
API Gateway HTTP API
        │
        ▼
Next.js Frontend
```
- EventBridge がソース別に Collector Lambda を起動し RSS の差分を見て新着記事かどうか判定
- Dispatcher Lambda が新着記事を SQS Raw Queue へ投入
- SQS Raw Queue から Queue Worker Lambda が collector → preprocessor → summarizer → postprocess を直列実行し、DynamoDB/S3 に書き込む
  - collector: 記事 URL から本文・メタデータを取得し、構造化したペイロードを返す
  - preprocessor: 本文の不要部分を除去し、要約に不要なノイズを軽減
  - summarizer: Cloudflare Workers AIで日本語要約を生成
  - postprocess: 要約や翻訳済みタイトルを DynamoDB/S3 に保存
- API Gateway HTTP API（裏側は Content API Lambda）で一覧・詳細・要約生成エンドポイントを提供
### frontend
- Next.js 14（Amplify Hosting）が一覧・詳細画面を表示
- 要約ボタンを押すと Content API Lambda 経由で Queue Worker Lambda に要約生成を依頼し、summarizer Lambda が完了するまで 1.5 秒間隔で状態を取得

## ディレクトリ
| パス | 役割 |
| --- | --- |
| `backend/` | Lambda 群 |
| `frontend/` | Next.js 14 App Router |
| `infra/terraform/` | Terraform スタック |

## ライセンス
学習・ポートフォリオ目的です。RSS 配信元や LLM ベンダーの規約を順守し、商用利用は控えてください。改善点があれば Issue/PR で連絡いただけると助かります。
