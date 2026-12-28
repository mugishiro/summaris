environment    = "prod"
aws_region     = "ap-northeast-1"
aws_account_id = "123456789012"

project_name = "news"

default_tags = {
  Project     = "news"
  Environment = "prod"
}

alarm_notification_emails = []

enable_frontend_hosting = false

enable_lambda_deployment   = true
enable_article_index_reads = true

# Keep disabled for other deployments. This explicitly trusts mugishiro/summaris on GitHub.
enable_github_deploy = false

prompt_secret_name = ""

enable_raw_archive_lifecycle   = true
detail_ttl_seconds             = 172800
detail_pending_timeout_seconds = 900

scheduler_sources = [
  {
    id                  = "bbc-world"
    name                = "BBC World News"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://feeds.bbci.co.uk/news/world/rss.xml" }
  },
  {
    id                  = "nhk-news"
    name                = "NHK News"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://news.web.nhk/n-data/conf/na/rss/cat0.xml" }
  },
  {
    id                  = "al-jazeera-english"
    name                = "Al Jazeera English"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://www.aljazeera.com/xml/rss/all.xml" }
  },
  {
    id                  = "dw-world"
    name                = "Deutsche Welle World"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://rss.dw.com/rdf/rss-en-world" }
  },
  {
    id                  = "el-pais"
    name                = "EL PAÍS"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada" }
  },
  {
    id                  = "straits-times"
    name                = "The Straits Times"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://www.straitstimes.com/news/world/rss.xml" }
  },
  {
    id                  = "times-of-india"
    name                = "The Times of India"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://timesofindia.indiatimes.com/rssfeedstopstories.cms" }
    settings            = { max_new_items = 50 }
  },
  {
    id                  = "africanews"
    name                = "Africanews"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://www.africanews.com/feed/rss" }
    settings            = { max_new_items = 10 }
  },
  {
    id                  = "allafrica-latest"
    name                = "AllAfrica Latest"
    schedule_expression = "rate(6 hours)"
    endpoint            = { url = "https://allafrica.com/tools/headlines/rdf/latest/headlines.rdf" }
  },
]

enable_static_frontend              = true
enable_monitoring                   = false
enable_pipeline_monitor             = true
enable_table_point_in_time_recovery = false
summarizer_provider                 = "bedrock"
bedrock_model_id                    = "apac.amazon.nova-micro-v1:0"
enable_title_translation            = true
title_translation_provider          = "bedrock"
title_translation_model_id          = "apac.amazon.nova-lite-v1:0"
max_daily_title_translations        = 700
enable_summary_translation          = false
max_daily_summaries                 = 100
