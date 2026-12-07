# 분석 영상 채널 (spec 022, FR-002·FR-003). 회원 전용이라 비공개 재생(authorized)이다.
#
# - 송출 키는 채널과 함께 자동으로 생긴다. 이 스택은 data "aws_ivs_stream_key"를 쓰지 않아
#   키 값이 Terraform 상태에 남지 않는다(research R3). 사람이 CLI로 바로 SSM SecureString
#   /tms/smoke-live/ivs-stream-key에 옮긴다(quickstart §2).
# - 녹화하지 않는다(recording_configuration_arn 없음).

resource "aws_ivs_channel" "live" {
  name         = "tms-smoke-live"
  type         = "BASIC"
  latency_mode = "LOW"
  authorized   = true
}

# 재생 출입증(ES384 JWT) 검사용 공개 키. 비밀 키는 이 스택에 없다 —
# 사람이 SSM /tms/smoke-live/playback-private-key에 넣고 사이트 API만 읽는다(research R4).
resource "aws_ivs_playback_key_pair" "live" {
  name       = "tms-smoke-live-playback"
  public_key = var.playback_public_key
}
