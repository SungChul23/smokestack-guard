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

variable "smoke_alert_email" {
  description = "연기 경고 메일을 받을 주소(spec 106). tfvars·파일에 쓰지 않고 TF_VAR_smoke_alert_email로 넘긴다. 비우면 구독을 만들지 않는다(다른 일로 apply할 때 안전)"
  type        = string
  sensitive   = true
  default     = ""
}

variable "smoke_alert_dashboard_url" {
  description = "경고 메일에 넣는 관제 화면 주소(비밀 아님). 비우면 메일에서 그 줄을 뺀다"
  type        = string
  default     = "https://smokestack-guard.store"
}

variable "ops_alert_topic_name" {
  description = "경고 메일 Lambda·DLQ 알람을 보낼 운영 토픽 이름(tms-collection 스택이 만든다)"
  type        = string
  default     = "tms-collector-alerts"
}

variable "ivs_budget_usd" {
  description = "IVS(영상) 월 예산 (USD). 카메라 3대 동시 시청 기준 $150 (B 결정 2026-12-09, spec 105). 알림만 하고 송출을 막지 않는다"
  type        = number
  default     = 150
}

variable "cameras" {
  description = <<-EOT
    연기 라이브 카메라 목록 (spec 105 contracts/s3-layout.md). 순서 = 화면 순서.
    id는 경로·API 값으로 그대로 쓰므로 영문 소문자·숫자만. 카메라마다 IVS 채널·기록 경로·수명 주기·송출 키 SSM 자리가 생긴다.
    kooks1은 2026-12-09 전의 채널(tms-smoke-live)을 이어 쓴다(channel.tf moved).
  EOT
  type = list(object({
    id   = string
    name = string
  }))
  default = [
    { id = "kooks1", name = "Tata - Kooksfabriek 1" },
    { id = "kooks2", name = "Tata - Kooksfabriek 2" },
    { id = "hoogovens67", name = "Tata - Hoogovens 6&7" },
  ]

  validation {
    condition     = alltrue([for c in var.cameras : can(regex("^[a-z0-9]+$", c.id))]) && length(distinct([for c in var.cameras : c.id])) == length(var.cameras)
    error_message = "카메라 id는 영문 소문자·숫자만, 서로 달라야 한다."
  }

  validation {
    condition     = contains([for c in var.cameras : c.id], "kooks1")
    error_message = "kooks1이 있어야 한다(기존 채널을 이어 쓰는 카메라). 빼려면 channel.tf의 moved를 먼저 정리한다."
  }
}

variable "smoke_live_user_names" {
  description = "본인 IAM 사용자로 연기 라이브를 콘솔에서 보고 로컬에서 시험할 사용자 이름 (비밀 아님). 그룹 tms-smoke-live-users"
  type        = list(string)
  default     = ["de-ai-08"]
}
