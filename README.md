# World News Digest
This web service periodically collects articles from major global news sites and displays them. For each article, you can trigger an on-demand summary, which is generated in Japanese.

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
