output "vpc_connection_arn" {
  description = "Quick VPC 연결 (상태가 AVAILABLE인지 콘솔·CLI로 확인)"
  value       = aws_quicksight_vpc_connection.this.arn
}

output "db_reader_secret_name" {
  description = "읽기 전용 DB 계정 비밀 이름 (값은 사람이 put-secret-value로 넣는다)"
  value       = aws_secretsmanager_secret.db_reader.name
}

output "rds_data_source_arn" {
  description = "Quick RDS 데이터 소스 (data_source_enabled = false면 null)"
  value       = one(aws_quicksight_data_source.rds[*].arn)
}

output "athena_data_source_arn" {
  description = "Quick Athena 데이터 소스 (data_source_enabled = false면 null)"
  value       = one(aws_quicksight_data_source.athena[*].arn)
}

output "ops_bucket" {
  description = "현황판 버킷 (요약 ops/, Athena 결과 athena-results/)"
  value       = aws_s3_bucket.ops.bucket
}

output "collect_function_name" {
  description = "요약 수집 Lambda (지난 기록: aws lambda invoke --payload '{\"from\":…,\"to\":…}')"
  value       = module.ops_collect.function_name
}
