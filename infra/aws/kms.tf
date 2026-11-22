# KMS key for RDS encryption at rest + backups, and for envelope encryption
# of SSM SecureString parameters and Secrets Manager secrets.
resource "aws_kms_key" "agency_os" {
  description             = "Agency OS platform key — RDS storage/backups, SSM SecureString, Secrets Manager"
  deletion_window_in_days = 30

  key_usage          = "ENCRYPT_DECRYPT"
  is_enabled         = true

  tags = merge(var.common_tags, { Name = "agency-os-kms" })
}

resource "aws_kms_alias" "agency_os" {
  name          = "alias/agency-os-platform-key"
  target_key_id = aws_kms_key.agency_os.id
}

data "aws_caller_identity" "current" {}
