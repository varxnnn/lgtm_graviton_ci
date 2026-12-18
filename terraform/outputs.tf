output "telemetry_buckets" {
  value = { for k, v in aws_s3_bucket.telemetry : k => v.bucket }
}

output "telemetry_role_arns" {
  value = { for k, v in aws_iam_role.telemetry : k => v.arn }
}
