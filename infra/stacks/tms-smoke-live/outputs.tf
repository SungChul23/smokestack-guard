# B에게 줄 값 (spec 022, FR-012). 송출 키·재생 비밀 키·접근 키는 출력하지 않는다.

output "channel_arn" {
  description = "IVS 채널 ARN (작업자 송출 확인, 재생 토큰의 aws:channel-arn)"
  value       = aws_ivs_channel.live.arn
}

output "ingest_url" {
  description = "작업자 송출 주소. 뒤에 송출 키(SSM /tms/smoke-live/ivs-stream-key)를 붙인다"
  value       = "rtmps://${aws_ivs_channel.live.ingest_endpoint}:443/app/"
}

output "playback_url" {
  description = "재생 주소. 서명 토큰을 ?token= 으로 붙여야 재생된다"
  value       = aws_ivs_channel.live.playback_url
}

output "bucket" {
  description = "기록 버킷 (접두어 smoke-live/)"
  value       = aws_s3_bucket.live.bucket
}

output "worker_user" {
  description = "작업자 IAM 사용자 (접근 키는 사람이 발급)"
  value       = aws_iam_user.worker.name
}
