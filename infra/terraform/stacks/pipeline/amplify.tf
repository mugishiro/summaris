data "aws_iam_policy_document" "amplify_service_assume" {
  count = var.enable_frontend_hosting ? 1 : 0

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["amplify.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "amplify_service" {
  count = var.enable_frontend_hosting ? 1 : 0

  name               = "${local.project_prefix}-amplify-service"
  assume_role_policy = data.aws_iam_policy_document.amplify_service_assume[0].json

  tags = merge(var.default_tags, {
    Environment = var.environment
    Service     = "frontend"
  })
}

resource "aws_iam_role_policy_attachment" "amplify_service_admin" {
  count      = var.enable_frontend_hosting ? 1 : 0
  role       = aws_iam_role.amplify_service[0].name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess-Amplify"
}

resource "aws_amplify_app" "frontend" {
  count    = var.enable_frontend_hosting ? 1 : 0
  name     = "${local.project_prefix}-frontend"
  platform = "WEB_COMPUTE"

  iam_service_role_arn = aws_iam_role.amplify_service[0].arn
  repository           = trimspace(var.frontend_repository) != "" ? var.frontend_repository : null
  access_token         = trimspace(var.amplify_github_access_token) != "" ? var.amplify_github_access_token : null
  build_spec           = file("${path.module}/../../../../amplify.yml")

  environment_variables = merge(
    {
      NEXT_PUBLIC_API_BASE_URL = "${aws_apigatewayv2_api.content.api_endpoint}/${local.api_stage_name}"
      NEWS_API_BASE_URL        = "${aws_apigatewayv2_api.content.api_endpoint}/${local.api_stage_name}"
    },
    length(var.frontend_revalidate_secret) > 0 ? { REVALIDATE_SECRET = var.frontend_revalidate_secret } : {},
    var.frontend_additional_environment_variables
  )

  dynamic "custom_rule" {
    for_each = local.custom_domain_name != "" ? [local.custom_domain_name] : []
    content {
      source = "https://www.${custom_rule.value}/<*>"
      target = "https://${custom_rule.value}/<*>"
      status = "301"
    }
  }

  tags = merge(var.default_tags, {
    Environment = var.environment
    Service     = "frontend"
  })
}

resource "aws_amplify_branch" "frontend" {
  count       = var.enable_frontend_hosting ? 1 : 0
  app_id      = aws_amplify_app.frontend[0].id
  branch_name = var.frontend_branch_name
  stage       = var.frontend_stage

  enable_auto_build = var.frontend_enable_auto_build
  framework         = "Next.js - SSR"

  tags = merge(var.default_tags, {
    Environment = var.environment
    Service     = "frontend"
  })
}

data "aws_route53_zone" "frontend_custom_domain" {
  count        = (local.custom_domain_name != "" && var.enable_frontend_hosting && !var.create_frontend_dns_zone) ? 1 : 0
  name         = local.custom_domain_name
  private_zone = false
}

resource "aws_route53_zone" "frontend_custom_domain" {
  count = (local.custom_domain_name != "" && var.enable_frontend_hosting && var.create_frontend_dns_zone) ? 1 : 0
  name  = local.custom_domain_name
  tags  = var.default_tags
}

resource "aws_amplify_domain_association" "frontend_domain" {
  count = (local.custom_domain_name != "" && var.enable_frontend_hosting) ? 1 : 0

  app_id      = aws_amplify_app.frontend[0].id
  domain_name = local.custom_domain_name

  wait_for_verification = true

  dynamic "sub_domain" {
    for_each = var.frontend_custom_domain_subdomains
    content {
      branch_name = aws_amplify_branch.frontend[0].branch_name
      prefix      = sub_domain.value
    }
  }

  depends_on = [
    aws_amplify_branch.frontend,
    data.aws_route53_zone.frontend_custom_domain,
    aws_route53_zone.frontend_custom_domain
  ]
}
