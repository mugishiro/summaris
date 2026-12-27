resource "aws_s3_bucket" "frontend_static" {
  count         = var.enable_static_frontend ? 1 : 0
  bucket        = "${local.project_prefix}-frontend-${var.aws_account_id}"
  force_destroy = false
  tags          = var.default_tags
}

resource "aws_s3_bucket_public_access_block" "frontend_static" {
  count                   = var.enable_static_frontend ? 1 : 0
  bucket                  = aws_s3_bucket.frontend_static[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_cloudfront_origin_access_control" "frontend_static" {
  count                             = var.enable_static_frontend ? 1 : 0
  name                              = "${local.project_prefix}-frontend"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "content_api_path" {
  count   = var.enable_static_frontend ? 1 : 0
  name    = "${local.project_prefix}-api-path"
  runtime = "cloudfront-js-2.0"
  publish = true
  code    = <<-JS
    function handler(event) {
      var request = event.request;
      request.uri = request.uri.replace(/^\/api\//, '/').replace(/^\/cluster\//, '/clusters/').replace(/\/detail$/, '/summaries');
      return request;
    }
  JS
}

resource "aws_cloudfront_cache_policy" "frontend_static" {
  count       = var.enable_static_frontend ? 1 : 0
  name        = "${local.project_prefix}-static-cache"
  default_ttl = 86400
  min_ttl     = 0
  max_ttl     = 31536000
  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_brotli = true
    enable_accept_encoding_gzip   = true
    cookies_config { cookie_behavior = "none" }
    headers_config { header_behavior = "none" }
    query_strings_config { query_string_behavior = "none" }
  }
}

resource "aws_cloudfront_cache_policy" "content_api" {
  count       = var.enable_static_frontend ? 1 : 0
  name        = "${local.project_prefix}-api-no-cache"
  default_ttl = 0
  min_ttl     = 0
  max_ttl     = 0
  parameters_in_cache_key_and_forwarded_to_origin {
    cookies_config { cookie_behavior = "none" }
    headers_config { header_behavior = "none" }
    query_strings_config { query_string_behavior = "none" }
  }
}

# Only successful list responses opt into a shared cache using s-maxage.
resource "aws_cloudfront_cache_policy" "article_list" {
  count       = var.enable_static_frontend ? 1 : 0
  name        = "${local.project_prefix}-article-list"
  default_ttl = 0
  min_ttl     = 0
  max_ttl     = 30

  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_brotli = true
    enable_accept_encoding_gzip   = true
    cookies_config { cookie_behavior = "none" }
    headers_config { header_behavior = "none" }
    query_strings_config {
      query_string_behavior = "whitelist"
      query_strings { items = ["limit", "view"] }
    }
  }
}

resource "aws_cloudfront_origin_request_policy" "content_api" {
  count = var.enable_static_frontend ? 1 : 0
  name  = "${local.project_prefix}-api-request"
  cookies_config { cookie_behavior = "none" }
  headers_config {
    header_behavior = "whitelist"
    headers { items = ["Accept", "Content-Type"] }
  }
  query_strings_config { query_string_behavior = "all" }
}

resource "aws_cloudfront_distribution" "frontend_static" {
  count               = var.enable_static_frontend ? 1 : 0
  enabled             = true
  is_ipv6_enabled     = true
  default_root_object = "index.html"
  comment             = "${local.project_prefix} static news frontend"
  price_class         = "PriceClass_200"

  origin {
    domain_name              = aws_s3_bucket.frontend_static[0].bucket_regional_domain_name
    origin_id                = "static-site"
    origin_access_control_id = aws_cloudfront_origin_access_control.frontend_static[0].id
  }

  origin {
    domain_name = replace(aws_apigatewayv2_api.content.api_endpoint, "https://", "")
    origin_id   = "content-api"
    origin_path = "/${local.api_stage_name}"
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  default_cache_behavior {
    target_origin_id       = "static-site"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD", "OPTIONS"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = aws_cloudfront_cache_policy.frontend_static[0].id
  }

  # Must precede /api/* so detail polling and POSTs retain their no-cache policy.
  ordered_cache_behavior {
    path_pattern           = "/api/clusters"
    target_origin_id       = "content-api"
    viewer_protocol_policy = "https-only"
    allowed_methods        = ["GET", "HEAD", "OPTIONS"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = aws_cloudfront_cache_policy.article_list[0].id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.content_api_path[0].arn
    }
  }

  ordered_cache_behavior {
    path_pattern             = "/api/*"
    target_origin_id         = "content-api"
    viewer_protocol_policy   = "https-only"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = aws_cloudfront_cache_policy.content_api[0].id
    origin_request_policy_id = aws_cloudfront_origin_request_policy.content_api[0].id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.content_api_path[0].arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
  viewer_certificate {
    cloudfront_default_certificate = true
  }
  tags = var.default_tags
}

resource "aws_s3_bucket_policy" "frontend_static" {
  count  = var.enable_static_frontend ? 1 : 0
  bucket = aws_s3_bucket.frontend_static[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.frontend_static[0].arn}/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.frontend_static[0].arn } }
    }]
  })
}

output "static_frontend_url" {
  value = try("https://${aws_cloudfront_distribution.frontend_static[0].domain_name}", null)
}

output "static_frontend_bucket" {
  value = try(aws_s3_bucket.frontend_static[0].id, null)
}

output "static_frontend_distribution_id" {
  value = try(aws_cloudfront_distribution.frontend_static[0].id, null)
}
