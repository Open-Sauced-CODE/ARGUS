# ARGUS sample Terraform workspace for the plan scanner (testbeds/sample_tfplan).
# plan.json in this folder is the matching `terraform show -json tfplan` output.
# Intentional DPDP / CIS gaps: a tagged personal-data bucket without lifecycle expiry or access
# logging, SSH open to the internet on a public EC2 instance whose role can read that bucket,
# a public Lambda function URL running with AdministratorAccess, and an unencrypted RDS instance.

terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
}

provider "aws" {
  region = "ap-south-1"
}

resource "aws_s3_bucket" "customer_records" {
  bucket = "acme-customer-records-prod"
  tags = {
    DataClassification = "personal"
    Owner              = "payments"
  }
}

resource "aws_s3_bucket_public_access_block" "customer_records" {
  bucket                  = aws_s3_bucket.customer_records.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = false
}

resource "aws_s3_bucket_versioning" "customer_records" {
  bucket = aws_s3_bucket.customer_records.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "customer_records" {
  bucket = aws_s3_bucket.customer_records.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket" "audit_logs" {
  count  = 2
  bucket = "acme-audit-logs-${count.index}"
  tags = {
    DataClassification = "internal"
  }
}

resource "aws_security_group" "web" {
  name   = "acme-web-sg"
  vpc_id = "vpc-0f3a9c1d2b4e5f607"

  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_iam_role" "web" {
  name = "acme-web-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_policy" "records_rw" {
  name = "acme-records-rw"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "RecordsReadWrite"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject"]
      Resource = ["arn:aws:s3:::acme-customer-records-prod/*"]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "web_records" {
  role       = aws_iam_role.web.name
  policy_arn = aws_iam_policy.records_rw.arn
}

resource "aws_iam_instance_profile" "web" {
  name = "acme-web-profile"
  role = aws_iam_role.web.name
}

resource "aws_instance" "web" {
  ami                         = "ami-0dee22c13ea7a9a67"
  instance_type               = "t3.small"
  associate_public_ip_address = true
  iam_instance_profile        = aws_iam_instance_profile.web.name
  vpc_security_group_ids      = [aws_security_group.web.id]
  tags = {
    Name = "acme-web-1"
  }
}

resource "aws_iam_role" "reports_lambda" {
  name = "acme-reports-lambda-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "reports_admin" {
  role       = aws_iam_role.reports_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

resource "aws_lambda_function" "reports" {
  function_name = "acme-reports"
  role          = aws_iam_role.reports_lambda.arn
  runtime       = "python3.12"
  handler       = "app.handler"
  filename      = "reports.zip"
}

resource "aws_lambda_function_url" "reports" {
  function_name      = aws_lambda_function.reports.function_name
  authorization_type = "NONE"
}

resource "aws_db_instance" "ledger" {
  identifier          = "acme-ledger-db"
  engine              = "postgres"
  instance_class      = "db.t4g.micro"
  allocated_storage   = 20
  username            = "ledger_admin"
  manage_master_user_password = true
  storage_encrypted   = false
  skip_final_snapshot = true
  tags = {
    DataClassification = "confidential"
  }
}
