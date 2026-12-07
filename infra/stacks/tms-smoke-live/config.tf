# 사이트 API 설정값 (spec 022, FR-010, research R2).
#
# 서버는 배포·부팅 때 /tms/app/config/* 파라미터를 <이름 대문자, - → _> 환경 변수로 컨테이너에 넣는다
# (tms-app/server-user-data.sh). 그래서 여기 두면 tms-app을 고치지 않고 다음 API 배포부터
# SMOKE_LIVE_BUCKET 등 5개 환경 변수로 들어간다. 비밀값은 여기 두지 않는다(이름만).

locals {
  api_config = {
    "smoke-live-bucket"             = aws_s3_bucket.live.bucket
    "smoke-live-prefix"             = local.prefix
    "smoke-live-channel-arn"        = aws_ivs_channel.live.arn
    "smoke-live-playback-url"       = aws_ivs_channel.live.playback_url
    "smoke-live-playback-key-param" = "/tms/smoke-live/playback-private-key"
  }
}

resource "aws_ssm_parameter" "api_config" {
  for_each    = local.api_config
  name        = "/tms/app/config/${each.key}"
  description = "Smoke live demo config for the site API (022)"
  type        = "String"
  value       = each.value
}
