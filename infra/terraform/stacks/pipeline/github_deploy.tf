variable "enable_github_deploy" {
  description = "Allow the main release workflow of mugishiro/summaris to publish this production site's application code"
  type        = bool
  default     = false

  validation {
    condition = !var.enable_github_deploy || (
      var.environment == "prod" && var.project_name == "news" && var.aws_region == "ap-northeast-1" &&
      var.enable_static_frontend && var.enable_lambda_deployment && var.enable_pipeline_monitor
    )
    error_message = "The release workflow targets prod-news in Tokyo with the static site and all five functions enabled."
  }
}

variable "github_oidc_provider_arn" {
  description = "Existing AWS GitHub OIDC provider ARN if the account already has one"
  type        = string
  default     = ""
}

locals {
  github_issuer = "token.actions.githubusercontent.com"
  github_repo   = "mugishiro/summaris"
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.enable_github_deploy && var.github_oidc_provider_arn == "" ? 1 : 0
  url            = "https://${local.github_issuer}"
  client_id_list = ["sts.amazonaws.com"]
  tags           = var.default_tags
}

resource "aws_iam_role" "github_deploy" {
  count = var.enable_github_deploy ? 1 : 0
  name  = "${local.project_prefix}-github-deploy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = {
        Federated = var.github_oidc_provider_arn != "" ? var.github_oidc_provider_arn : aws_iam_openid_connect_provider.github[0].arn
      }
      Action = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.github_issuer}:aud"                 = "sts.amazonaws.com"
          "${local.github_issuer}:repository_id"       = "1080507571"
          "${local.github_issuer}:repository_owner_id" = "47667209"
          "${local.github_issuer}:job_workflow_ref"    = "${local.github_repo}/.github/workflows/release.yml@refs/heads/main"
          "${local.github_issuer}:sub" = [
            "repo:${local.github_repo}:ref:refs/heads/main",
            "repo:mugishiro@47667209/summaris@1080507571:ref:refs/heads/main"
          ]
        }
      }
    }]
  })
  # The runner can discover its destination without listing other sites.
  tags = merge(var.default_tags, {
    DistributionId = aws_cloudfront_distribution.frontend_static[0].id
    SiteDomain     = aws_cloudfront_distribution.frontend_static[0].domain_name
  })
}

resource "aws_iam_role_policy" "github_deploy" {
  count = var.enable_github_deploy ? 1 : 0
  role  = aws_iam_role.github_deploy[0].id
  name  = "${local.project_prefix}-publish"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["iam:ListRoleTags"]
        Resource = aws_iam_role.github_deploy[0].arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.frontend_static[0].arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = "${aws_s3_bucket.frontend_static[0].arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
        Resource = aws_cloudfront_distribution.frontend_static[0].arn
      },
      {
        Effect = "Allow"
        Action = ["lambda:GetFunctionConfiguration", "lambda:UpdateFunctionCode"]
        Resource = [
          module.lambda_content_api[0].arn, module.lambda_summarizer[0].arn, module.lambda_queue_worker[0].arn,
          module.lambda_dispatcher[0].arn, module.lambda_monitor[0].arn
        ]
      }
    ]
  })
}
