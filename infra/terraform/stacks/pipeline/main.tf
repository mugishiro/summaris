terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.61"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

locals {
  article_index_name = "public-by-acquisition"
  project_prefix     = "${var.environment}-${var.project_name}"
  summarizer_arn     = var.enable_lambda_deployment ? module.lambda_summarizer[0].arn : var.summarizer_lambda_arn
  dispatcher_arn     = var.enable_lambda_deployment ? module.lambda_dispatcher[0].arn : var.dispatcher_lambda_arn
  queue_worker_arn   = var.enable_lambda_deployment ? module.lambda_queue_worker[0].arn : var.queue_worker_lambda_arn
  content_api_name   = "${local.project_prefix}-content-api"
  content_api_invoke = var.enable_lambda_deployment ? module.lambda_content_api[0].invoke_arn : var.content_api_lambda_invoke_arn
  raw_archive_suffix = coalesce(var.raw_archive_suffix, substr(md5("${var.aws_account_id}-${var.environment}"), 0, 8))
  api_stage_name     = var.environment
  alarm_topic_name = (
    var.alarm_sns_topic_name != null && trimspace(var.alarm_sns_topic_name) != ""
  ) ? trimspace(var.alarm_sns_topic_name) : "${local.project_prefix}-alerts"
  custom_domain_name = trimspace(var.frontend_custom_domain_name)
  lambda_packages = {
    for name, package in {
      summarizer   = var.summarizer_package
      dispatcher   = var.dispatcher_package
      queue_worker = var.queue_worker_package
      content_api  = var.content_api_package
      monitor      = var.monitor_package
    } : name => coalesce(package, "${path.module}/../../../../dist/${name}.zip")
  }
}

data "aws_partition" "current" {}
