# World News Digest
This web service periodically collects articles from major global news sites and displays them. For each article, you can trigger an on-demand summary, which is generated in Japanese.

## Low-cost public deployment

The production example uses a private S3 bucket and CloudFront's HTTPS domain for the frontend. It does not require Amplify, GitHub authentication, a custom domain, or Cloudflare credentials. Foreign-language headlines are translated into Japanese with Claude Haiku 4.5 on Amazon Bedrock during ingestion and saved with the original title. Unchanged headlines reuse the saved translation. Translation attempts are capped at 1,000 per UTC day, independently of summaries; oversized inputs and unfinished model responses are rejected. Japanese summaries use Amazon Nova Micro only when requested and are cached for 12 hours. Summary generation attempts are capped at 100 per UTC day across the site (resets at 09:00 Japan time). AWS usage charges still apply.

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

To translate existing headlines after enabling this setting, run the bounded backfill (omit `--apply` for a dry run):

```bash
python3 backend/tools/backfill_titles.py \
  --table "$(terraform -chdir=infra/terraform/stacks/pipeline output -raw summary_table_name)" \
  --usage-table "$(terraform -chdir=infra/terraform/stacks/pipeline output -raw source_status_table_name)" \
  --apply
```

The backfill uses the same daily translation budget as ingestion. It changes only translated-title fields, preserving summaries, article order and expiry. Failed translations retain the original headline; an article summary is never substituted for its title.

Keep the production Terraform state and configuration backed up securely; state files and credentials are intentionally ignored by Git. Do not reuse a saved plan after rebuilding Lambda ZIPs; generate a new plan so the package hashes match the deployed code. The standard `npm run build` still builds the SSR app, while `build:static` builds an isolated copy and writes the deployable site to `dist/frontend`.

GitHub Actions runs backend tests with test credentials, mocked API client tests, a static frontend build, and Terraform format/validation checks. These checks work without a deployed API or AWS credentials. Set `TEST_CONTENT_API_URL` explicitly to run the additional live API integration tests shown above.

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
