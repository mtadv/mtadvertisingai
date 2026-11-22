# DB subnet group — two private subnets in different AZs.
resource "aws_db_subnet_group" "agency_os" {
  name       = "agency-os-db-subnet-group"
  subnet_ids = var.private_subnet_ids

  tags = merge(var.common_tags, { Name = "agency-os-db-subnet-group" })
}

# Security group for RDS: Postgres 5432 inbound ONLY from the app security group.
# No 0.0.0.0/0 ingress ever.
resource "aws_security_group" "agency_os_rds" {
  name        = "agency-os-rds"
  description = "Agency OS RDS Postgres — inbound from app SG only"
  vpc_id      = var.vpc_id

  ingress {
    description = "Postgres from app tier"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    security_groups = [var.app_security_group_id]
  }

  egress {
    description = "Allow all outbound (for patching, etc.)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = merge(var.common_tags, { Name = "agency-os-rds-sg" })
}

# DB parameter group: log slow queries for operational visibility.
resource "aws_db_parameter_group" "agency_os" {
  name   = "agency-os-postgres16"
  family = var.db_parameter_group_family

  parameter {
    name  = "log_min_duration_statement"
    value = "1000" # ms; log statements slower than 1s
  }

  tags = merge(var.common_tags, { Name = "agency-os-db-parameter-group" })
}

# RDS instance: db.t4g.micro, single-AZ, 20 GB gp3, encrypted, backups 7 days,
# deletion protection ON, final snapshot on destroy.
resource "aws_db_instance" "agency_os" {
  identifier       = "agency-os-db"
  instance_class   = var.db_instance_class
  engine           = "postgres"
  engine_version   = "16"
  allocated_storage = var.db_allocated_storage
  storage_type     = "gp3"
  db_name          = var.db_name
  username         = var.db_username
  # Password is managed by Secrets Manager — never a literal here.
  password         = random_password.db_master_password.result

  db_subnet_group_name           = aws_db_subnet_group.agency_os.name
  vpc_security_group_ids         = [aws_security_group.agency_os_rds.id]
  db_parameter_group_name        = aws_db_parameter_group.agency_os.name
  kms_key_id                     = aws_kms_key.agency_os.arn
  storage_encrypted              = true
  backup_retention_period        = var.db_backup_retention_days
  backup_window                  = "03:00-04:00"
  maintenance_window             = "sun-04:00-sun-05:00"
  deletion_protection            = true
  skip_final_snapshot            = false
  final_snapshot_identifier      = "agency-os-db-final-${var.environment}"
  auto_minor_version_upgrade     = true
  multi_az                       = false
  publicly_accessible            = false
  apply_immediately              = false
  performance_insights_enabled   = false
  monitoring_interval            = 0

  tags = merge(var.common_tags, { Name = "agency-os-db" })

  lifecycle {
    prevent_destroy = true # guard against accidental terraform destroy
  }
}

# Random master password — stored in Secrets Manager, never written to state as plaintext
# beyond what Terraform already tracks (state must be encrypted at rest).
resource "random_password" "db_master_password" {
  length  = 32
  special = false
  upper   = true
  lower   = true
  number  = true

  keepers = {
    db_instance = aws_db_instance.agency_os.id
  }
}
