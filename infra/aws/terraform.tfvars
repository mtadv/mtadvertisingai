# Copy to terraform.tfvars and fill in your values. NEVER commit real secrets.
aws_region   = "eu-north-1"
environment  = "dev"
project      = "agency-os"
cost_center  = "mtadv"

# Your existing VPC and two private subnets in different AZs.
vpc_id              = "vpc-xxxxxxxx"
private_subnet_ids  = ["subnet-xxxxxxxx", "subnet-yyyyyyyy"]

# Security group of the app/task that needs Postgres 5432 access.
app_security_group_id = "sg-xxxxxxxx"

# KMS principals — ARNs in your account.
kms_key_administrator_arn = "arn:aws:iam::677556876638:role/AgencyOS-Admin"
kms_key_user_arns = [
  "arn:aws:iam::677556876638:role/agency-os-app-dev",
]

db_instance_class      = "db.t4g.micro"
db_allocated_storage   = 20
db_backup_retention_days = 7

db_name     = "agency_os"
db_username = "agencyos"

common_tags = {
  Project   = "agency-os"
  ManagedBy = "terraform"
  CostCenter = "mtadv"
}
