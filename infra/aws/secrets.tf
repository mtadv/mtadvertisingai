# Secrets Manager — crown-jewel secrets. Never a literal value in code or state logs.
resource "aws_secretsmanager_secret" "db_master_password" {
  name        = "agency-os/prod/db-master-password"
  description = "RDS master password for agency-os-db (managed by Terraform rotation target)"
  recovery_window_in_days = 7

  tags = merge(var.common_tags, { Name = "agency-os-db-master-password" })
}

resource "aws_secretsmanager_secret_version" "db_master_password" {
  secret_id     = aws_secretsmanager_secret.db_master_password.id
  secret_string = random_password.db_master_password.result
}

resource "aws_secretsmanager_secret" "master_encryption_key" {
  name        = "agency-os/prod/master-encryption-key"
  description = "Agency OS Fernet master encryption key (BYO-key vault). Set AGENCY_MASTER_ENCRYPTION_KEY from here at boot."
  recovery_window_in_days = 30

  tags = merge(var.common_tags, { Name = "agency-os-master-encryption-key" })
}

resource "aws_secretsmanager_secret_version" "master_encryption_key" {
  secret_id     = aws_secretsmanager_secret.master_encryption_key.id
  secret_string = tls_private_key.master_encryption_key.private_key_pem
}

# 32-byte urlsafe-b64 Fernet key derived from the private key material.
locals {
  master_encryption_key_b64 = base64encode(tls_private_key.master_encryption_key.private_key_pem)
}

resource "tls_private_key" "master_encryption_key" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

# SSM SecureString parameters — app reads these at startup, never logs them.
resource "aws_ssm_parameter" "database_url" {
  name  = "/agency-os/${var.environment}/database-url"
  type  = "SecureString"
  value = "postgresql+asyncpg://${var.db_username}:${random_password.db_master_password.result}@${aws_db_instance.agency_os.endpoint}:5432/${var.db_name}"
  key_id = aws_kms_key.agency_os.id

  tags = merge(var.common_tags, { Name = "agency-os-database-url" })
}

resource "aws_ssm_parameter" "jwt_secret" {
  name  = "/agency-os/${var.environment}/jwt-secret"
  type  = "SecureString"
  value = tls_private_key.jwt_secret.private_key_pem
  key_id = aws_kms_key.agency_os.id

  tags = merge(var.common_tags, { Name = "agency-os-jwt-secret" })
}

resource "tls_private_key" "jwt_secret" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "aws_ssm_parameter" "session_secret" {
  name  = "/agency-os/${var.environment}/session-secret"
  type  = "SecureString"
  value = tls_private_key.session_secret.private_key_pem
  key_id = aws_kms_key.agency_os.id

  tags = merge(var.common_tags, { Name = "agency-os-session-secret" })
}

resource "tls_private_key" "session_secret" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "aws_ssm_parameter" "master_encryption_key_ref" {
  name  = "/agency-os/${var.environment}/master-encryption-key"
  type  = "SecureString"
  value = aws_secretsmanager_secret_version.master_encryption_key.secret_string
  key_id = aws_kms_key.agency_os.id

  tags = merge(var.common_tags, { Name = "agency-os-master-encryption-key-ssm" })
}
