resource "aws_sns_topic" "alerts" {
  name = local.alarm_topic_name

  tags = merge(var.default_tags, {
    Name        = local.alarm_topic_name
    Environment = var.environment
    Service     = "monitoring"
  })
}

resource "aws_sns_topic_subscription" "alert_emails" {
  for_each = {
    for email in var.alarm_notification_emails : trimspace(email) => trimspace(email)
    if email != null && trimspace(email) != ""
  }

  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_cloudwatch_dashboard" "pipeline" {
  count          = var.enable_monitoring ? 1 : 0
  dashboard_name = "${local.project_prefix}-pipeline"
  dashboard_body = templatefile("${path.module}/templates/dashboard.json.tpl", {
    content_api_name   = var.enable_lambda_deployment ? module.lambda_content_api[0].name : "content-api"
    summarizer_name    = var.enable_lambda_deployment ? module.lambda_summarizer[0].name : "summarizer"
    dispatcher_name    = var.enable_lambda_deployment ? module.lambda_dispatcher[0].name : "dispatcher"
    queue_worker_name  = var.enable_lambda_deployment ? module.lambda_queue_worker[0].name : "queue-worker"
    summary_table_name = module.summary_table.name
    raw_queue_name     = module.raw_queue.queue_name
    region             = var.aws_region
  })
}

resource "aws_cloudwatch_metric_alarm" "summarizer_errors" {
  count               = var.enable_lambda_deployment && var.enable_monitoring ? 1 : 0
  alarm_name          = "${local.project_prefix}-summarizer-errors"
  alarm_description   = "prod summarizer Lambda errors detected (sum >= 1 in 5 minutes)"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.summarizer_error_alarm_threshold
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  dimensions = {
    FunctionName = module.lambda_summarizer[0].name
  }
}

resource "aws_cloudwatch_metric_alarm" "queue_worker_errors" {
  count               = var.enable_lambda_deployment && var.enable_monitoring ? 1 : 0
  alarm_name          = "${local.project_prefix}-queue-worker-errors"
  alarm_description   = "Queue worker Lambda errors detected (sum >= 1 in 5 minutes)"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.queue_worker_error_alarm_threshold
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  dimensions = {
    FunctionName = module.lambda_queue_worker[0].name
  }
}

resource "aws_cloudwatch_metric_alarm" "dispatcher_failures" {
  count               = var.enable_monitoring && length(var.scheduler_sources) > 0 ? 1 : 0
  alarm_name          = "${local.project_prefix}-dispatcher-failures"
  alarm_description   = "Feed delivery or Dispatcher execution failed after retries"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.dispatcher_dlq_alarm_threshold
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 300
  statistic           = "Maximum"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  dimensions = {
    QueueName = aws_sqs_queue.dispatcher_dlq[0].name
  }
}

resource "aws_cloudwatch_metric_alarm" "api_gateway_5xx" {
  count               = var.enable_monitoring ? 1 : 0
  alarm_name          = "${local.project_prefix}-api-5xx"
  alarm_description   = "prod content API has 5xx responses (sum >= 5 in 5 minutes)"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.api_gateway_5xx_alarm_threshold
  metric_name         = "5xx"
  namespace           = "AWS/ApiGateway"
  period              = 300
  statistic           = "Sum"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  dimensions = {
    ApiId = aws_apigatewayv2_api.content.id
    Stage = aws_apigatewayv2_stage.content.name
  }
}
