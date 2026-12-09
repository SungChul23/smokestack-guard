# B에게 줄 값 (spec 022, FR-012). 송출 키·재생 비밀 키·접근 키는 출력하지 않는다.
# 2026-12-09 카메라 3대: 채널마다 값이 달라 카메라 id별 지도로 낸다.

output "channels" {
  description = "카메라 id별 IVS 채널 ARN·송출 주소·재생 주소. 송출 주소는 계정 단위라 세 카메라가 같고, 뒤에 붙이는 송출 키(SSM /tms/smoke-live/ivs-stream-key/<camera>)로 채널이 정해진다. 재생 주소는 서명 토큰(?token=)이 있어야 재생된다"
  value = {
    for id, ch in aws_ivs_channel.live : id => {
      channel_arn  = ch.arn
      ingest_url   = "rtmps://${ch.ingest_endpoint}:443/app/"
      playback_url = ch.playback_url
    }
  }
}

output "stream_key_params" {
  description = "카메라 id별 송출 키 SSM 이름 (값은 사람이 quickstart §2로 넣는다)"
  value       = { for id in keys(local.cameras) : id => "/tms/smoke-live/ivs-stream-key/${id}" }
}

output "bucket" {
  description = "기록 버킷 (카메라마다 접두어 smoke-live/<camera>/)"
  value       = aws_s3_bucket.live.bucket
}

output "worker_user" {
  description = "작업자 IAM 사용자 (접근 키는 사람이 발급)"
  value       = aws_iam_user.worker.name
}
