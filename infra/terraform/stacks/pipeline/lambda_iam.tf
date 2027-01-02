resource "aws_iam_role" "lambda" {
  count = var.enable_lambda_deployment ? 1 : 0

  name               = "${local.project_prefix}-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json

  tags = merge(var.default_tags, {
    Service = "lambda-shared"
  })
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy_attachment" "lambda_basic" {
  count      = var.enable_lambda_deployment ? 1 : 0
  role       = aws_iam_role.lambda[0].name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy_attachment" "lambda_bedrock" {
  count      = var.enable_lambda_deployment ? 1 : 0
  role       = aws_iam_role.lambda[0].name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/AmazonBedrockFullAccess"
}

resource "aws_iam_role_policy" "lambda_inline" {
  count = var.enable_lambda_deployment ? 1 : 0

  name   = "${local.project_prefix}-lambda-inline"
  role   = aws_iam_role.lambda[0].id
  policy = data.aws_iam_policy_document.lambda_inline.json
}

data "aws_iam_policy_document" "lambda_inline" {
  statement {
    sid    = "SecretsManagerAccess"
    effect = "Allow"
    actions = [
      "secretsmanager:GetSecretValue"
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:*"
    ]
  }

  statement {
    sid    = "DynamoDBSummaryAccess"
    effect = "Allow"
    actions = [
      "dynamodb:PutItem",
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:Scan",
      "dynamodb:UpdateItem"
    ]
    resources = [
      module.summary_table.arn,
      "${module.summary_table.arn}/index/*"
    ]
  }

  statement {
    sid    = "SourceStatusAccess"
    effect = "Allow"
    actions = [
      "dynamodb:Query",
      "dynamodb:BatchWriteItem",
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:PutItem"
    ]
    resources = [module.source_status_table.arn]
  }

  statement {
    sid    = "S3Access"
    effect = "Allow"
    actions = [
      "s3:PutObject"
    ]
    resources = [
      "${module.raw_archive_bucket.bucket_arn}/*"
    ]
  }

  statement {
    sid       = "ReadArchivedArticles"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${module.raw_archive_bucket.bucket_arn}/raw/*"]
  }

  statement {
    sid    = "AmazonTranslate"
    effect = "Allow"
    actions = [
      "translate:TranslateText"
    ]
    resources = ["*"]
  }

  statement {
    sid    = "SQSSendMessage"
    effect = "Allow"
    actions = [
      "sqs:SendMessage"
    ]
    resources = concat([module.raw_queue.queue_arn], aws_sqs_queue.dispatcher_dlq[*].arn)
  }

  statement {
    sid    = "SQSConsumerAccess"
    effect = "Allow"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:DeleteMessageBatch",
      "sqs:GetQueueAttributes",
      "sqs:ChangeMessageVisibility",
      "sqs:ChangeMessageVisibilityBatch"
    ]
    resources = [
      module.raw_queue.queue_arn
    ]
  }


  statement {
    sid    = "AlertTopicPublish"
    effect = "Allow"
    actions = [
      "sns:Publish"
    ]
    resources = [aws_sns_topic.alerts.arn]
  }
}
