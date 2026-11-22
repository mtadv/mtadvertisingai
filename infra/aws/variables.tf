variable "aws_region" {
  description = "AWS region for all provisioned resources"
  type        = string
  default     = "eu-north-1"
  validation {
    condition     = contains(["eu-north-1", "us-east-1", "eu-west-1"], var.aws_region)
    error_message = "Region must be eu-north-1, us-east-1, or eu-west-1 (budget-capped regions)."
  }
}

variable "project" {
  description = "Project name used for resource naming and tagging"
  type        = string
  default     = "agency-os"
}

variable "environment" {
  description = "Deployment environment (dev|staging|prod)"
  type        = string
  default     = "dev"
  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "Environment must be dev, staging, or prod."
  }
}

variable "vpc_id" {
  description = "Existing VPC ID to deploy RDS into"
  type        = string
}

variable "private_subnet_ids" {
  description = "Two private subnet IDs (different AZs) for the RDS subnet group"
  type        = list(string)
  validation {
    condition     = length(var.private_subnet_ids) == 2
    error_message = "Exactly two private subnet IDs are required."
  }
}

variable "app_security_group_id" {
  description = "Security group of the app/task that needs Postgres access"
  type        = string
}

variable "db_instance_class" {
  description = "RDS instance class — must stay within the ~$30–45/mo footprint"
  type        = string
  default     = "db.t4g.micro"
  validation {
    condition     = can(regex("^db\\.t4g\\.micro$", var.db_instance_class))
    error_message = "Instance class must be db.t4g.micro to stay inside the locked budget."
  }
}

variable "db_allocated_storage" {
  description = "RDS storage in GB (gp3)"
  type        = number
  default     = 20
}

variable "db_backup_retention_days" {
  description = "RDS automated backup retention (days)"
  type        = number
  default     = 7
}

variable "kms_key_administrator_arn" {
  description = "ARN of the IAM principal that can administer the KMS key"
  type        = string
}

variable "kms_key_user_arns" {
  description = "ARNs of IAM principals that can use the KMS key (encrypt/decrypt)"
  type        = list(string)
  default     = []
}

variable "cost_center" {
  description = "Cost center tag value"
  type        = string
  default     = "mtadv"
}

variable "db_name" {
  description = "Initial database name"
  type        = string
  default     = "agency_os"
}

variable "db_username" {
  description = "Master username for RDS (password is generated and stored in Secrets Manager)"
  type        = string
  default     = "agencyos"
}

variable "db_parameter_group_family" {
  description = "DB parameter group family"
  type        = string
  default     = "postgres16"
}

variable "common_tags" {
  description = "Common tags applied to all resources"
  type        = map(string)
  default = {
    Project   = "agency-os"
    ManagedBy = "terraform"
    CostCenter = "mtadv"
  }
}

locals {
  common_tags = merge(var.common_tags, { Environment = var.environment })
}
