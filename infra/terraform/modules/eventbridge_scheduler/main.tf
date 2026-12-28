locals {
  sources = { for source in var.sources : source.id => source }
}

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.environment}-${var.project_name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json

  tags = merge(var.tags, {
    Environment = var.environment
    Service     = "eventbridge-scheduler"
  })
}

data "aws_iam_policy_document" "invoke_dispatcher" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [var.dispatcher_arn]
  }
  statement {
    actions   = ["sqs:SendMessage"]
    resources = [var.dispatcher_dlq_arn]
  }
}

resource "aws_iam_role_policy" "invoke_dispatcher" {
  name   = "${var.environment}-${var.project_name}-scheduler-invoke"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.invoke_dispatcher.json
}

resource "aws_scheduler_schedule" "this" {
  for_each   = local.sources
  depends_on = [aws_iam_role_policy.invoke_dispatcher]

  name        = substr("${var.environment}-${var.project_name}-${each.key}", 0, 64)
  description = coalesce(each.value.description, "Schedule for ${each.value.name}")

  schedule_expression          = each.value.schedule_expression
  schedule_expression_timezone = try(each.value.timezone, null)

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = var.dispatcher_arn
    role_arn = aws_iam_role.scheduler.arn
    dead_letter_config {
      arn = var.dispatcher_dlq_arn
    }
    input = jsonencode(
      merge(
        {
          source = {
            id   = each.value.id
            name = each.value.name
          }
        },
        try(each.value.endpoint.url, null) != null ? {
          endpoint = {
            url = each.value.endpoint.url
          }
        } : {},
        each.value.settings != null && try(each.value.settings.threshold_seconds, null) != null ? {
          threshold_seconds = each.value.settings.threshold_seconds
        } : {},
        each.value.settings != null && try(each.value.settings.force_fetch, null) != null ? {
          force_fetch = each.value.settings.force_fetch
        } : {},
        try(each.value.settings.max_new_items, null) != null ? {
          max_new_items = each.value.settings.max_new_items
        } : {}
      )
    )
  }

  state = "ENABLED"
}
