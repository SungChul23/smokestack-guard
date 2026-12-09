# 분석 영상 채널 (spec 022, FR-002·FR-003). 회원 전용이라 비공개 재생(authorized)이다.
# 카메라마다 채널 하나(2026-12-09, 카메라 3대). 한 송출 키로 여러 채널에 보낼 수 없다.
#
# - 송출 키는 채널과 함께 자동으로 생긴다. 이 스택은 data "aws_ivs_stream_key"를 쓰지 않아
#   키 값이 Terraform 상태에 남지 않는다(research R3). 사람이 CLI로 바로 SSM SecureString
#   /tms/smoke-live/ivs-stream-key/<camera>에 옮긴다(quickstart §2).
# - 녹화하지 않는다(recording_configuration_arn 없음).

resource "aws_ivs_channel" "live" {
  for_each = local.cameras

  # kooks1은 기존 채널 이름을 그대로 둔다(이름을 바꾸면 다시 만들어질 수 있어 송출 키·재생 주소가 바뀐다).
  name         = each.key == "kooks1" ? "tms-smoke-live" : "tms-smoke-live-${each.key}"
  type         = "BASIC"
  latency_mode = "LOW"
  authorized   = true
}

# 기존 단일 채널을 kooks1로 옮긴다(state 명령 없이). 이후 기존 채널·송출 키·재생 주소가 그대로다.
moved {
  from = aws_ivs_channel.live
  to   = aws_ivs_channel.live["kooks1"]
}

# 재생 출입증(ES384 JWT) 검사용 공개 키. 리전 단위라 세 채널이 같이 쓴다(토큰 안의 채널 ARN으로 채널이 정해짐).
# 비밀 키는 이 스택에 없다 —
# 사람이 SSM /tms/smoke-live/playback-private-key에 넣고 사이트 API만 읽는다(research R4).
resource "aws_ivs_playback_key_pair" "live" {
  name       = "tms-smoke-live-playback"
  public_key = var.playback_public_key
}
