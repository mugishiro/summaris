module "lambda_summarizer" {
  count  = var.enable_lambda_deployment ? 1 : 0
  source = "../../modules/lambda_function"

  function_name    = "${local.project_prefix}-summarizer"
  role_arn         = aws_iam_role.lambda[0].arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.11"
  filename         = local.lambda_packages.summarizer
  source_code_hash = var.enable_github_deploy ? null : filebase64sha256(local.lambda_packages.summarizer)
  timeout          = 180

  environment = {
    SUMMARY_TABLE_NAME                   = module.summary_table.name
    RAW_BUCKET_NAME                      = module.raw_archive_bucket.bucket_name
    DETAIL_TTL_SECONDS                   = tostring(var.detail_ttl_seconds)
    DETAIL_PENDING_TIMEOUT_SECONDS       = tostring(var.detail_pending_timeout_seconds)
    ALERT_TOPIC_ARN                      = aws_sns_topic.alerts.arn
    ENABLE_SUMMARY_TRANSLATION           = tostring(var.enable_summary_translation)
    CLOUDFLARE_TRANSLATE_MODEL_ID        = var.cloudflare_translate_model_id
    CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS = tostring(var.cloudflare_translate_timeout_seconds)
    CLOUDFLARE_TRANSLATE_SOURCE_LANG     = var.cloudflare_translate_source_lang
    BEDROCK_MODEL_ID                     = var.bedrock_model_id
    PROMPT_SECRET_NAME                   = var.prompt_secret_name
    SUMMARIZER_PROVIDER                  = var.summarizer_provider
    CLOUDFLARE_ACCOUNT_ID                = var.cloudflare_account_id
    CLOUDFLARE_MODEL_ID                  = var.cloudflare_model_id
    CLOUDFLARE_TIMEOUT_SECONDS           = tostring(var.cloudflare_timeout_seconds)
    CLOUDFLARE_API_TOKEN_SECRET_NAME     = var.cloudflare_api_token_secret_name
    SOURCE_STATUS_TABLE                  = module.source_status_table.name
    MAX_DAILY_SUMMARIES                  = tostring(var.max_daily_summaries)
  }

  tags = merge(var.default_tags, { Service = "summarizer" })
}

module "lambda_dispatcher" {
  count  = var.enable_lambda_deployment ? 1 : 0
  source = "../../modules/lambda_function"

  function_name    = "${local.project_prefix}-dispatcher"
  role_arn         = aws_iam_role.lambda[0].arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.11"
  filename         = local.lambda_packages.dispatcher
  source_code_hash = var.enable_github_deploy ? null : filebase64sha256(local.lambda_packages.dispatcher)
  timeout          = 55

  environment = {
    RAW_QUEUE_URL       = module.raw_queue.queue_url
    SUMMARY_TABLE_NAME  = module.summary_table.name
    SOURCE_STATUS_TABLE = module.source_status_table.name
  }

  tags = merge(var.default_tags, { Service = "dispatcher" })
}

module "lambda_queue_worker" {
  count  = var.enable_lambda_deployment ? 1 : 0
  source = "../../modules/lambda_function"

  function_name    = "${local.project_prefix}-queue-worker"
  role_arn         = aws_iam_role.lambda[0].arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.11"
  filename         = local.lambda_packages.queue_worker
  source_code_hash = var.enable_github_deploy ? null : filebase64sha256(local.lambda_packages.queue_worker)
  timeout          = 240

  environment = {
    SUMMARY_TABLE_NAME                   = module.summary_table.name
    RAW_BUCKET_NAME                      = module.raw_archive_bucket.bucket_name
    ENABLE_TITLE_TRANSLATION             = tostring(var.enable_title_translation)
    TITLE_TRANSLATION_PROVIDER           = var.title_translation_provider
    TITLE_TRANSLATION_MODEL_ID           = var.title_translation_model_id
    MAX_DAILY_TITLE_TRANSLATIONS         = tostring(var.max_daily_title_translations)
    SOURCE_STATUS_TABLE                  = module.source_status_table.name
    TRANSLATE_REGION                     = var.aws_region
    SUMMARY_TTL_SECONDS                  = tostring(var.summary_ttl_seconds)
    CLOUDFLARE_ACCOUNT_ID                = var.cloudflare_account_id
    CLOUDFLARE_TRANSLATE_MODEL_ID        = var.cloudflare_translate_model_id
    CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS = tostring(var.cloudflare_translate_timeout_seconds)
    CLOUDFLARE_TRANSLATE_SOURCE_LANG     = var.cloudflare_translate_source_lang
    CLOUDFLARE_API_TOKEN_SECRET_NAME     = var.cloudflare_api_token_secret_name
  }

  tags = merge(var.default_tags, { Service = "queue-worker" })
}

module "lambda_content_api" {
  count  = var.enable_lambda_deployment ? 1 : 0
  source = "../../modules/lambda_function"

  function_name    = local.content_api_name
  role_arn         = aws_iam_role.content_api[0].arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.11"
  filename         = local.lambda_packages.content_api
  source_code_hash = var.enable_github_deploy ? null : filebase64sha256(local.lambda_packages.content_api)
  timeout          = 10
  memory_size      = 512

  environment = {
    SUMMARY_TABLE_NAME             = module.summary_table.name
    ARTICLE_INDEX_NAME             = var.enable_article_index_reads ? local.article_index_name : ""
    SUMMARIZER_LAMBDA_ARN          = local.summarizer_arn
    DETAIL_TTL_SECONDS             = tostring(var.detail_ttl_seconds)
    DETAIL_PENDING_TIMEOUT_SECONDS = tostring(var.detail_pending_timeout_seconds)
    ALERT_TOPIC_ARN                = aws_sns_topic.alerts.arn
  }

  tags = merge(var.default_tags, { Service = "content-api" })

  depends_on = [aws_iam_role_policy.content_api]
}
