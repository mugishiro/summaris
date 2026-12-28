variable "enable_pipeline_monitor" {
  description = "Run hourly ingestion, queue, summary and site checks without a dashboard"
  type        = bool
  default     = false
}

locals {
  monitor_enabled = var.enable_lambda_deployment && var.enable_pipeline_monitor
  monitor_name    = "${local.project_prefix}-monitor"
}

resource "aws_cloudwatch_log_group" "monitor" {
  count             = local.monitor_enabled ? 1 : 0
  name              = "/aws/lambda/${local.monitor_name}"
  retention_in_days = 14
  tags              = var.default_tags
}

resource "aws_iam_role" "monitor" {
  count              = local.monitor_enabled ? 1 : 0
  name               = local.monitor_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
  tags               = var.default_tags
}

resource "aws_iam_role_policy" "monitor" {
  count = local.monitor_enabled ? 1 : 0
  name  = local.monitor_name
  role  = aws_iam_role.monitor[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.monitor[0].arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:GetQueueAttributes"]
        Resource = concat([module.raw_queue.queue_arn, module.raw_queue.dlq_arn], aws_sqs_queue.dispatcher_dlq[*].arn)
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Scan"]
        Resource = module.summary_table.arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem"]
        Resource = module.source_status_table.arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem"]
        Resource = module.source_status_table.arn
        Condition = {
          "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["MONITOR"] }
        }
      },
      {
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = aws_sns_topic.alerts.arn
      }
    ]
  })
}

module "lambda_monitor" {
  count            = local.monitor_enabled ? 1 : 0
  source           = "../../modules/lambda_function"
  function_name    = local.monitor_name
  role_arn         = aws_iam_role.monitor[0].arn
  filename         = local.lambda_packages.monitor
  source_code_hash = var.enable_github_deploy ? null : filebase64sha256(local.lambda_packages.monitor)
  timeout          = 90
  memory_size      = 256
  environment = {
    SUMMARY_TABLE_NAME  = module.summary_table.name
    SOURCE_STATUS_TABLE = module.source_status_table.name
    RAW_QUEUE_URL       = module.raw_queue.queue_url
    DLQ_URL             = module.raw_queue.dlq_url
    DISPATCHER_DLQ_URL  = try(aws_sqs_queue.dispatcher_dlq[0].url, "")
    ALERT_TOPIC_ARN     = aws_sns_topic.alerts.arn
    FEEDS               = jsonencode({ for s in var.scheduler_sources : s.id => s.endpoint.url if try(s.endpoint.url, null) != null })
    PUBLIC_URL          = var.enable_static_frontend ? "https://${aws_cloudfront_distribution.frontend_static[0].domain_name}" : ""
    PENDING_TIMEOUT     = tostring(var.detail_pending_timeout_seconds)
  }
  tags       = var.default_tags
  depends_on = [aws_iam_role_policy.monitor]
}

resource "aws_cloudwatch_event_rule" "monitor" {
  count               = local.monitor_enabled ? 1 : 0
  name                = local.monitor_name
  schedule_expression = "cron(45 * * * ? *)"
  tags                = var.default_tags
}

resource "aws_lambda_permission" "monitor" {
  count         = local.monitor_enabled ? 1 : 0
  statement_id  = "HourlyHealthCheck"
  action        = "lambda:InvokeFunction"
  function_name = module.lambda_monitor[0].name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.monitor[0].arn
}

resource "aws_cloudwatch_event_target" "monitor" {
  count      = local.monitor_enabled ? 1 : 0
  rule       = aws_cloudwatch_event_rule.monitor[0].name
  arn        = module.lambda_monitor[0].arn
  depends_on = [aws_lambda_permission.monitor]
}
