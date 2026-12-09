# 사이트 API 설정값 (spec 022, FR-010, research R2).
#
# 서버는 배포·부팅 때 /tms/app/config/* 파라미터를 <이름 대문자, - → _> 환경 변수로 컨테이너에 넣는다
# (tms-app/server-user-data.sh). 그래서 여기 두면 tms-app을 고치지 않고 다음 API 배포부터
# SMOKE_LIVE_BUCKET 등 4개 환경 변수로 들어간다. 비밀값은 여기 두지 않는다(이름만).
#
# 2026-12-09 카메라 3대: smoke-live-channel-arn·smoke-live-playback-url 대신 smoke-live-cameras 하나
# (JSON, 카메라 id → {name, channel_arn, playback_url}, 순서 = 화면 순서. spec 105 plan "API 3").
# jsonencode는 객체 키를 알파벳순으로 바꾸므로 카메라 목록 순서대로 직접 이어 붙인다.

locals {
  cameras_json = "{${join(",", [for c in var.cameras : "${jsonencode(c.id)}:${jsonencode({
    name         = c.name
    channel_arn  = aws_ivs_channel.live[c.id].arn
    playback_url = aws_ivs_channel.live[c.id].playback_url
  })}"])}}"

  api_config = {
    "smoke-live-bucket"             = aws_s3_bucket.live.bucket
    "smoke-live-prefix"             = local.prefix
    "smoke-live-cameras"            = local.cameras_json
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
