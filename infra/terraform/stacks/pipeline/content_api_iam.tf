resource "aws_iam_role" "content_api" {
  count              = var.enable_lambda_deployment ? 1 : 0
  name               = local.content_api_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
  tags               = merge(var.default_tags, { Service = "content-api" })
}

resource "aws_iam_role_policy" "content_api" {
  count = var.enable_lambda_deployment ? 1 : 0
  name  = local.content_api_name
  role  = aws_iam_role.content_api[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.content_api_lambda[0].arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Scan"]
        Resource = module.summary_table.arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Query"]
        Resource = "${module.summary_table.arn}/index/${local.article_index_name}"
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = local.summarizer_arn
      },
      {
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = aws_sns_topic.alerts.arn
      }
    ]
  })
}
