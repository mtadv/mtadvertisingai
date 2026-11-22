# KMS key for RDS encryption at rest + backups, and for envelope encryption
# of SSM SecureString parameters and Secrets Manager secrets.
resource "aws_kms_key" "agency_os" {
  description             = "Agency OS platform key — RDS storage/backups, SSM SecureString, Secrets Manager"
  deletion_window_in_days = 30
  deletion_pending        = false # never auto-destroy; requires explicit two-step remove

  key_spec           = "SYMMETRIC_DEFAULT"
  key_usage          = "ENCRYPT_DECRYPT"
  customer_master_key_spec = "SYMMETRIC_DEFAULT" # AWS provider dual-schema compat
  is_enabled         = true
  origin             = "AWS_KMS"

  tags = merge(var.common_tags, { Name = "agency-os-kms" })
}

resource "aws_kms_alias" "agency_os" {
  name          = "alias/agency-os-platform-key"
  target_key_id = aws_kms_key.agency_os.id
}

resource "aws_kms_key_policy" "agency_os" {
  key_id = aws_kms_key.agency_os.id

  policy = jsonencode({
    Version = "2012-10-17"
    Id      = "key-default-1"
    Statement = [
      {
        Sid       = "Enable IAM User Permissions"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid    = "Allow administrator to administer the key"
        Effect = "Allow"
        Principal = {
          AWS = var.kms_key_administrator_arn
        }
        Action = [
          "kms:Create*", "kms:Describe*", "kms:Enable*", "kms:List*",
          "kms:Put*", "kms:Update*", "kms:Revoke*", "kms:Disable*",
          "kms:Get*", "kms:Delete*", "kms:TagResource", "kms:UntagResource",
          "kms:ScheduleKeyDeletion", "kms:CancelKeyDeletion",
        ]
        Resource = "*"
      },
      {
        Sid    = "Allow users to use the key"
        Effect = "Allow"
        Principal = {
          AWS = var.kms_key_user_arns
        }
        Action = [
          "kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*",
          "kms:DescribeKey",
        ]
        Resource = "*"
      },
      {
        Sid    = "Allow RDS to use the key for storage encryption"
        Effect = "Allow"
        Principal = { Service = "rds.amazonaws.com" }
        Action = [
          "kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*",
          "kms:CreateGrant", "kms:DescribeKey",
        ]
        Resource = "*"
        Condition = {
          StringEquals = {
            "kms:ViaService" = "rds.${var.aws_region}.amazonaws.com"
            "kms:CallerAccount" = data.aws_caller_identity.current.account_id
          }
        }
      },
    ]
  })
}

data "aws_caller_identity" "current" {}
