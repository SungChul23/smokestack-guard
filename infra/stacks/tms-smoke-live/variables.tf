variable "playback_public_key" {
  description = "IVS 재생 키 쌍의 공개 키 PEM (ECDSA P-384, 사람이 openssl로 만든다). 비밀 아님. 짝인 비밀 키는 SSM /tms/smoke-live/playback-private-key에 사람이 넣는다."
  type        = string

  validation {
    condition     = can(regex("-----BEGIN PUBLIC KEY-----", var.playback_public_key))
    error_message = "공개 키 PEM이어야 한다 (-----BEGIN PUBLIC KEY-----). 비밀 키를 넣지 않는다."
  }
}

variable "alert_email" {
  description = "IVS 예산 알림 메일 주소. tfvars에 쓰지 않고 TF_VAR_alert_email로 넘긴다."
  type        = string
  sensitive   = true
}

variable "ivs_budget_usd" {
  description = "IVS(영상) 월 예산 (USD)"
  type        = number
  default     = 50
}

variable "smoke_live_user_names" {
  description = "본인 IAM 사용자로 연기 라이브를 콘솔에서 보고 로컬에서 시험할 사용자 이름 (비밀 아님). 그룹 tms-smoke-live-users"
  type        = list(string)
  default     = ["de-ai-08"]
}
