output "db_endpoint" {
  value       = aws_db_instance.agency_os.endpoint
  description = "RDS endpoint for the app to connect to"
}

output "db_instance_id" {
  value       = aws_db_instance.agency_os.id
  description = "RDS instance identifier"
}

output "kms_key_id" {
  value     = aws_kms_key.agency_os.id
  sensitive = false
  description = "KMS key ID used for RDS and envelope encryption"
}

output "secrets_manager_db_password_arn" {
  value     = aws_secretsmanager_secret.db_master_password.arn
  sensitive = true
  description = "ARN of the DB master password secret (scope IAM to this)"
}

output "secrets_manager_master_key_arn" {
  value     = aws_secretsmanager_secret.master_encryption_key.arn
  sensitive = true
  description = "ARN of the Fernet master key secret"
}

output "ssm_parameter_names" {
  value     = [
    aws_ssm_parameter.database_url.name,
    aws_ssm_parameter.jwt_secret.name,
    aws_ssm_parameter.session_secret.name,
    aws_ssm_parameter.master_encryption_key_ref.name,
  ]
  sensitive = true
  description = "Names of SSM SecureString parameters (values are secret)"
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

output "rds_security_group_id" {
  value       = aws_security_group.agency_os_rds.id
  description = "RDS security group ID"
}
