output "state_machine_arn" {
  description = "추론 상태 머신 (수동 실행: --input '{\"force\": true}')"
  value       = aws_sfn_state_machine.inference.arn
}

output "results_bucket" {
  description = "추론 결과 버킷 (gold/·state/·code/)"
  value       = aws_s3_bucket.results.bucket
}

output "stage_topic_arn" {
  description = "단계 변경 알림 SNS 토픽"
  value       = aws_sns_topic.stage.arn
}

output "active_endpoints" {
  description = "활성 슬롯 → 엔드포인트 이름 (추론 코드·슬롯이 비면 빈 값)"
  value       = { for k, v in local.slot_env : k => v.endpoint }
}

output "lambda_names" {
  description = "Lambda 5개 이름"
  value       = { for k, f in aws_lambda_function.fn : k => f.function_name }
}

output "serving_repository_url" {
  description = "추론 서빙 이미지 저장소 (docker push 대상)"
  value       = aws_ecr_repository.serving.repository_url
}
