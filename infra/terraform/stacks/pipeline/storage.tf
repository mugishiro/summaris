module "summary_table" {
  source = "../../modules/dynamodb"

  table_name    = "${local.project_prefix}-summary"
  billing_mode  = "PAY_PER_REQUEST"
  hash_key      = "pk"
  range_key     = "sk"
  ttl_attribute = "expires_at"

  attributes = [
    {
      name = "pk"
      type = "S"
    },
    {
      name = "sk"
      type = "S"
    },
    {
      name = "list_pk"
      type = "S"
    },
    {
      name = "list_sk"
      type = "S"
    }
  ]

  global_secondary_indexes = {
    (local.article_index_name) = {
      hash_key  = "list_pk"
      range_key = "list_sk"
    }
  }

  point_in_time_recovery_enabled = var.enable_table_point_in_time_recovery

  tags = merge(var.default_tags, {
    Name        = "${local.project_prefix}-summary"
    Environment = var.environment
  })
}

module "source_status_table" {
  source = "../../modules/dynamodb"

  table_name    = "${local.project_prefix}-source-status"
  billing_mode  = "PAY_PER_REQUEST"
  hash_key      = "pk"
  range_key     = "sk"
  ttl_attribute = "expires_at"

  attributes = [
    {
      name = "pk"
      type = "S"
    },
    {
      name = "sk"
      type = "S"
    }
  ]

  point_in_time_recovery_enabled = var.enable_table_point_in_time_recovery

  tags = merge(var.default_tags, {
    Name        = "${local.project_prefix}-source-status"
    Environment = var.environment
  })
}

module "raw_archive_bucket" {
  source = "../../modules/s3_secure_bucket"

  bucket_name          = "${local.project_prefix}-raw-${local.raw_archive_suffix}"
  force_destroy        = true
  enable_versioning    = true
  enable_encryption    = true
  enable_public_block  = true
  encryption_algorithm = "AES256"

  tags = merge(var.default_tags, {
    Name        = "${local.project_prefix}-raw"
    Environment = var.environment
  })
}

resource "random_id" "ddb_export_suffix" {
  byte_length = 4
}

module "ddb_export_bucket" {
  source = "../../modules/s3_secure_bucket"

  bucket_name         = "${local.project_prefix}-ddb-export-${random_id.ddb_export_suffix.hex}"
  force_destroy       = false
  enable_versioning   = true
  enable_encryption   = true
  enable_public_block = true

  tags = merge(var.default_tags, {
    Name        = "${local.project_prefix}-ddb-export"
    Environment = var.environment
  })
}

data "aws_iam_policy_document" "ddb_export_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["dynamodb.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ddb_export" {
  name               = "${local.project_prefix}-ddb-export"
  assume_role_policy = data.aws_iam_policy_document.ddb_export_assume.json

  tags = merge(var.default_tags, {
    Service = "dynamodb-export"
  })
}

data "aws_iam_policy_document" "ddb_export_s3_access" {
  statement {
    sid    = "BucketActions"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetBucketLocation"
    ]
    resources = [module.ddb_export_bucket.bucket_arn]
  }

  statement {
    sid    = "ObjectActions"
    effect = "Allow"
    actions = [
      "s3:AbortMultipartUpload",
      "s3:DeleteObject",
      "s3:GetObject",
      "s3:ListMultipartUploadParts",
      "s3:PutObject",
      "s3:PutObjectTagging"
    ]
    resources = ["${module.ddb_export_bucket.bucket_arn}/*"]
  }
}

resource "aws_iam_role_policy" "ddb_export" {
  name   = "${local.project_prefix}-ddb-export-s3"
  role   = aws_iam_role.ddb_export.id
  policy = data.aws_iam_policy_document.ddb_export_s3_access.json
}

resource "aws_s3_bucket_lifecycle_configuration" "raw" {
  count  = var.enable_raw_archive_lifecycle ? 1 : 0
  bucket = module.raw_archive_bucket.bucket_id

  rule {
    id     = "expire-objects"
    status = "Enabled"

    filter {
      prefix = ""
    }

    expiration {
      days = 2
    }
  }
}
