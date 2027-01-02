# Feed delivery and execution failures are not article jobs. Keep them out of
# the worker queue and its redrive path.
resource "aws_sqs_queue" "dispatcher_dlq" {
  count                     = length(var.scheduler_sources) > 0 ? 1 : 0
  name                      = "${local.project_prefix}-dispatcher-dlq"
  message_retention_seconds = 14 * 86400
  sqs_managed_sse_enabled   = true
  tags                      = var.default_tags
}

resource "aws_lambda_function_event_invoke_config" "dispatcher" {
  count                  = var.enable_lambda_deployment && length(var.scheduler_sources) > 0 ? 1 : 0
  function_name          = module.lambda_dispatcher[0].name
  maximum_retry_attempts = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.dispatcher_dlq[0].arn
    }
  }

  depends_on = [aws_iam_role_policy.lambda_inline]
}

module "ingestion_scheduler" {
  count = length(var.scheduler_sources) > 0 ? 1 : 0

  # A new rate schedule can fire as soon as it is created. The consumer
  # must already know how to persist articles dispatched by the new feeds.
  depends_on = [module.lambda_queue_worker, aws_lambda_function_event_invoke_config.dispatcher]

  source             = "../../modules/eventbridge_scheduler"
  environment        = var.environment
  project_name       = var.project_name
  dispatcher_arn     = local.dispatcher_arn
  dispatcher_dlq_arn = aws_sqs_queue.dispatcher_dlq[0].arn
  sources            = var.scheduler_sources
  tags               = var.default_tags
}

module "raw_queue" {
  source = "../../modules/sqs"

  queue_name                    = "${local.project_prefix}-raw-queue"
  dlq_enabled                   = true
  visibility_timeout_seconds    = max(300, var.queue_worker_visibility_timeout_seconds)
  dlq_max_receive_count         = 10
  message_retention_seconds     = var.raw_queue_message_retention_seconds
  dlq_message_retention_seconds = var.raw_queue_dlq_retention_seconds
  tags = merge(var.default_tags, {
    Environment = var.environment
    Service     = "raw-queue"
  })
}

resource "aws_lambda_event_source_mapping" "queue_worker" {
  count = var.enable_lambda_deployment ? 1 : 0

  event_source_arn                   = module.raw_queue.queue_arn
  function_name                      = local.queue_worker_arn
  batch_size                         = 1
  maximum_batching_window_in_seconds = 5
  enabled                            = true
}
