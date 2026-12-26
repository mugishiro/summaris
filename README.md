# World News Digest
This web service periodically collects articles from major global news sites and displays them. Readers can request Japanese summaries when article text or a feed excerpt is available.

## Low-cost public deployment

The production example uses a private S3 bucket and CloudFront's HTTPS domain for the frontend. It does not require Amplify, GitHub authentication, a custom domain, or Cloudflare credentials. Each source is polled every six hours. Foreign-language headlines are translated into Japanese with Amazon Nova Lite on Amazon Bedrock during ingestion and saved with the original title. Unchanged headlines reuse the saved translation. Translation attempts are capped at 700 per UTC day independently of summaries. Oversized inputs and unfinished model responses are rejected. Japanese summaries use Amazon Nova Micro only when requested and are cached for up to 48 hours, until the article expires. Summary generation attempts are capped at 100 per UTC day across the site (resets at 09:00 Japan time). AWS usage charges still apply.

```bash
# From the repository root
python3 -m pip install -r backend/requirements-dev.txt
python3 backend/package_lambdas.py
python3 -m pytest backend/tests -q
npm ci --prefix frontend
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

aws s3 sync ../../../../dist/frontend/ "s3://$(terraform output -raw static_frontend_bucket)/"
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

GitHub Actions runs backend tests with test credentials, mocked API client tests, a static frontend build, Playwright tests of that export, and Terraform format/validation checks. Browser tests intercept all network requests locally. Set `TEST_CONTENT_API_URL` explicitly to run the additional live API integration tests shown above.

## Sources (Polling Interval)
- BBC World News (every 6 hours)
- NHK News (every 6 hours)
- Al Jazeera English (every 6 hours)
- Deutsche Welle (every 6 hours)
- EL PAIS (every 6 hours)
- The Straits Times (every 6 hours)
- The Times of India (every 6 hours)
- AllAfrica Latest (every 6 hours)

## Architecture

### Scheduled ingestion

EventBridge Scheduler runs each source every six hours. Step Functions runs a single
Dispatcher task with up to two retries. Dispatcher uses conditional GET with ETag
and Last-Modified when available, with an unconditional refresh after 24 hours.
It parses RSS, RDF and Atom, normalizes links, checks IDs in DynamoDB batches
and enqueues at most 20 new articles per source per run. A capped feed is checked
again without validators. Dated entries older than 48 hours are ignored.
Empty feeds produce no articles. HTTP and XML failures are retried.

SQS delivers one article per invocation of Queue Worker. The worker package
includes collector and postprocess as local Python modules. It fetches article
text, uses the feed excerpt when needed, archives available text in S3, translates
the headline and saves article data in DynamoDB. A permanent HTTP 403, 404 or
410 without an excerpt can still produce a linked headline. Transient failures
are retried through SQS. Invalid messages fail and eventually reach the DLQ.
Before fetching or translating, the worker conditionally claims the article
in the source status table. The 255-second claim outlasts the worker timeout
(240 seconds) and expires before the next normal SQS delivery (300 seconds).
An overlapping delivery can retry until the article is stored. A crash after
translation and before saving can still require another translation.
The original checker, collector, preprocessor and store Lambda resources are
retained for rollback. The current scheduled flow invokes Dispatcher and Queue Worker.

### Reading and generating summaries

CloudFront serves the static Next.js 15 export from S3. The entry point is
`frontend/components/static-news-page.tsx`. CloudFront rewrites
`/api/cluster/{id}/detail` to `/clusters/{id}/summaries` on API Gateway.
The Content API scans the short-lived table for lists and uses GetItem for
individual articles. IDs contain the source ID and a final URL digest.
The `bodySource` field identifies article text (`article`), a feed excerpt
(`rss`), an unavailable body (`headline_only`) or uncertain legacy data
(`unknown`). The UI labels excerpts and links headline-only entries directly
to the publisher. The API skips generation for these entries.

A POST claims an attempt with a timestamp and a unique ID, then invokes Queue
Worker asynchronously. The worker prefers the archived article, calls the
Summarizer Lambda only on demand and conditionally updates summary fields.
Nova must finish normally and return complete JSON with a nonempty
`summary_long` of up to 500 characters. Generating a summary leaves the
original article expiry unchanged. A cached summary is available only while
its article is still published.
Generation failures can be retried after 30 seconds, or at 00:00 UTC for the
daily quota. A pending attempt can be replaced after 15 minutes. The browser
polls the open article while visible with delays of 1, 2, 4, 8 and then 10 seconds.

### Verification and operations

Run `python3 backend/tools/check_pipeline.py` with read-only AWS access to
check queue sizes, overdue requests and the latest ingestion for each enabled
source. The tool exits with status 1 if the DLQ is nonempty, a pending job is
overdue or a source has no new articles within 24 hours. It does not consume
messages or create recurring resources.

Run `python3 backend/package_lambdas.py --only dispatcher --only queue_worker --only content_api --only summarizer`
to rebuild the active functions. Rebuild the worker
whenever collector, postprocess or a shared helper changes. Build all packages
for a fresh checkout. Check the production workspace, save a backup of the
Terraform state, and review the complete plan before applying changes.
Publish new static assets before replacing the HTML. Keep older assets available
for cached pages.

## Directories
| Path | Role |
| --- | --- |
| `backend/` | Lambda functions |
| `frontend/` | Next.js 15 App Router |
| `infra/terraform/` | Terraform stack |

## License
For learning and portfolio use. Please follow the RSS provider and LLM vendor terms, and avoid commercial use. Issues/PRs are welcome.
