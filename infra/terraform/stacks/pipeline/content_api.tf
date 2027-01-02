resource "aws_cloudwatch_log_group" "content_api_lambda" {
  count             = var.enable_lambda_deployment ? 1 : 0
  name              = "/aws/lambda/${local.content_api_name}"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "content_api_gateway" {
  name              = "/aws/apigateway/${local.project_prefix}-content"
  retention_in_days = 14
}

resource "aws_apigatewayv2_api" "content" {
  name          = "${local.project_prefix}-content-api"
  protocol_type = "HTTP"
  description   = "News summary content API"
}

resource "aws_apigatewayv2_integration" "content" {
  api_id                 = aws_apigatewayv2_api.content.id
  integration_type       = "AWS_PROXY"
  integration_uri        = local.content_api_invoke
  integration_method     = "POST"
  payload_format_version = "2.0"
  timeout_milliseconds   = 10000
}

resource "aws_apigatewayv2_route" "clusters" {
  api_id    = aws_apigatewayv2_api.content.id
  route_key = "GET /clusters"
  target    = "integrations/${aws_apigatewayv2_integration.content.id}"
}

resource "aws_apigatewayv2_route" "cluster_detail" {
  api_id    = aws_apigatewayv2_api.content.id
  route_key = "GET /clusters/{id}"
  target    = "integrations/${aws_apigatewayv2_integration.content.id}"
}

resource "aws_apigatewayv2_route" "cluster_detail_summaries_post" {
  api_id    = aws_apigatewayv2_api.content.id
  route_key = "POST /clusters/{id}/summaries"
  target    = "integrations/${aws_apigatewayv2_integration.content.id}"
}

resource "aws_apigatewayv2_route" "cluster_detail_summaries_get" {
  api_id    = aws_apigatewayv2_api.content.id
  route_key = "GET /clusters/{id}/summaries"
  target    = "integrations/${aws_apigatewayv2_integration.content.id}"
}

resource "aws_apigatewayv2_stage" "content" {
  api_id      = aws_apigatewayv2_api.content.id
  name        = local.api_stage_name
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.content_api_gateway.arn
    format = jsonencode({
      requestId = "$context.requestId",
      routeKey  = "$context.routeKey",
      status    = "$context.status",
      ip        = "$context.identity.sourceIp"
    })
  }
}

resource "aws_lambda_permission" "content_api_gateway" {
  count         = var.enable_lambda_deployment ? 1 : 0
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = module.lambda_content_api[0].name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.content.execution_arn}/*/*"
}
