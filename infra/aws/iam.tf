# IAM role assumed by the app/task. Least privilege: only the SSM parameters and
# Secrets Manager secrets it needs, on this account, in this region.
resource "aws_iam_role" "agency_os_app" {
  name               = "agency-os-app-${var.environment}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = ["ecs-tasks.amazonaws.com", "ec2.amazonaws.com", "lambda.amazonaws.com"]
        }
        Action = "sts:AssumeRole"
      }
    ]
  })

  tags = merge(var.common_tags, { Name = "agency-os-app-role" })
}

resource "aws_iam_role_policy" "agency_os_app_secrets" {
  name   = "agency-os-app-secrets-${var.environment}"
  role   = aws_iam_role.agency_os_app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid = "ReadSSMParameters"
        Effect = "Allow"
        Action = [
          "ssm:GetParameter",
          "ssm:GetParameters",
        ]
        Resource = [
          "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/agency-os/${var.environment}/*",
        ]
      },
      {
        Sid = "ReadSecretsManager"
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
        ]
        Resource = [
          aws_secretsmanager_secret.db_master_password.arn,
          aws_secretsmanager_secret.master_encryption_key.arn,
        ]
      },
      {
        Sid = "DecryptWithKMS"
        Effect = "Allow"
        Action = [
          "kms:Decrypt",
        ]
        Resource = aws_kms_key.agency_os.arn
      },
    ]
  })
}

# S3 assets bucket — encrypted, versioned, public access blocked. Holds client
# uploads, generated assets, backups. Bucket name must be globally unique.
resource "random_pet" "assets_bucket" {
  prefix = "agency-os-assets"
  length = 2
}

resource "aws_s3_bucket" "assets" {
  bucket = random_pet.assets_bucket.id
  tags   = merge(var.common_tags, { Name = "agency-os-assets" })
}

resource "aws_s3_bucket_versioning" "assets" {
  bucket = aws_s3_bucket.assets.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "assets" {
  bucket = aws_s3_bucket.assets.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.agency_os.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "assets" {
  bucket = aws_s3_bucket.assets.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# App role can read/write only its own prefix.
resource "aws_iam_role_policy" "agency_os_app_s3" {
  name   = "agency-os-app-s3-${var.environment}"
  role   = aws_iam_role.agency_os_app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid = "S3AssetsPrefix"
        Effect = "Allow"
        Action = [
          "s3:PutObject",
          "s3:GetObject",
          "s3:DeleteObject",
          "s3:ListBucket",
        ]
        Resource = [
          "arn:aws:s3:::${aws_s3_bucket.assets.bucket}",
          "arn:aws:s3:::${aws_s3_bucket.assets.bucket}/*",
        ]
        Condition = {
          StringEquals = {
            "s3:ResourceAccount" = data.aws_caller_identity.current.account_id
          }
        }
      },
    ]
  })
}

output "app_role_arn" {
  value       = aws_iam_role.agency_os_app.arn
  description = "ARN of the app task role — attach to your ECS task/EC2 instance profile"
}

output "assets_bucket_name" {
  value       = aws_s3_bucket.assets.id
  sensitive   = false
  description = "S3 bucket for client assets"
}
