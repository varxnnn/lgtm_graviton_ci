variable "aws_region" {
  description = "AWS region for S3 buckets and EKS cluster"
  type        = string
  default     = "eu-central-1"
}

variable "cluster_name" {
  description = "Sanitized EKS cluster name"
  type        = string
  default     = "example-eks-prod"
}

variable "bucket_prefix" {
  description = "Globally unique bucket prefix placeholder"
  type        = string
  default     = "example-123456789012-obs"
}

variable "loki_retention_days" {
  type    = number
  default = 30
}

variable "tempo_retention_days" {
  type    = number
  default = 14
}

variable "mimir_retention_days" {
  type    = number
  default = 90
}
