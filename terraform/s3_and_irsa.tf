locals {
  components = {
    loki = {
      bucket         = "${var.bucket_prefix}-loki"
      serviceaccount = "loki"
      retention_days = var.loki_retention_days
    }
    tempo = {
      bucket         = "${var.bucket_prefix}-tempo"
      serviceaccount = "tempo"
      retention_days = var.tempo_retention_days
    }
    mimir = {
      bucket         = "${var.bucket_prefix}-mimir"
      serviceaccount = "mimir"
      retention_days = var.mimir_retention_days
    }
  }
}

resource "aws_kms_key" "telemetry" {
  description             = "Customer-managed KMS key for LGTM telemetry S3 buckets"
  deletion_window_in_days = 7
  enable_key_rotation     = true
}

resource "aws_s3_bucket" "telemetry" {
  for_each = local.components
  bucket   = each.value.bucket
}

resource "aws_s3_bucket_public_access_block" "telemetry" {
  for_each                = local.components
  bucket                  = aws_s3_bucket.telemetry[each.key].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "telemetry" {
  for_each = local.components
  bucket   = aws_s3_bucket.telemetry[each.key].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.telemetry.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "telemetry" {
  for_each = local.components
  bucket   = aws_s3_bucket.telemetry[each.key].id

  rule {
    id     = "expire-old-telemetry"
    status = "Enabled"

    filter {}

    expiration {
      days = each.value.retention_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_s3_bucket_policy" "telemetry_tls_only" {
  for_each = local.components
  bucket   = aws_s3_bucket.telemetry[each.key].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource = [
        aws_s3_bucket.telemetry[each.key].arn,
        "${aws_s3_bucket.telemetry[each.key].arn}/*"
      ]
      Condition = {
        Bool = {
          "aws:SecureTransport" = "false"
        }
      }
    }]
  })

  depends_on = [aws_s3_bucket_public_access_block.telemetry]
}

resource "aws_iam_role" "telemetry" {
  for_each = local.components
  name     = "${var.cluster_name}-${each.key}-s3-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
}

resource "aws_iam_role_policy" "telemetry_s3" {
  for_each = local.components
  name     = "${each.key}-s3-rw"
  role     = aws_iam_role.telemetry[each.key].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ScopedTelemetryBucketRW"
        Effect = "Allow"
        Action = [
          "s3:ListBucket",
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject"
        ]
        Resource = [
          aws_s3_bucket.telemetry[each.key].arn,
          "${aws_s3_bucket.telemetry[each.key].arn}/*"
        ]
      },
      {
        Sid    = "ScopedTelemetryKMS"
        Effect = "Allow"
        Action = [
          "kms:Decrypt",
          "kms:DescribeKey",
          "kms:Encrypt",
          "kms:GenerateDataKey*"
        ]
        Resource = aws_kms_key.telemetry.arn
      }
    ]
  })
}

resource "aws_eks_pod_identity_association" "telemetry" {
  for_each        = local.components
  cluster_name    = var.cluster_name
  namespace       = "observability"
  service_account = each.value.serviceaccount
  role_arn        = aws_iam_role.telemetry[each.key].arn
}
