variable "domain_name" {
  description = "서비스 도메인 (서버 주소 api.<도메인>, CORS 출처 https://<도메인>)"
  type        = string
  default     = "smokestack-guard.store"
}

variable "alb_enabled" {
  description = "ALB와 api. 레코드를 켠다"
  type        = bool
  default     = false
}

variable "api_desired" {
  description = "API 서버 대수 0(꺼 둠)·1(개발)·2(시연)"
  type        = number
  default     = 0

  validation {
    condition     = contains([0, 1, 2], var.api_desired)
    error_message = "api_desired는 0, 1, 2 중 하나여야 한다."
  }
}

variable "agent_desired" {
  description = "에이전트 서버 대수 0(꺼 둠)·1(개발)·2(시연)"
  type        = number
  default     = 0

  validation {
    condition     = contains([0, 1, 2], var.agent_desired)
    error_message = "agent_desired는 0, 1, 2 중 하나여야 한다."
  }
}

variable "api_instance_type" {
  description = "API 서버 인스턴스 유형 (x86)"
  type        = string
  default     = "t3.small"
}

variable "agent_instance_type" {
  description = "에이전트 서버 인스턴스 유형 (x86, 메모리가 부족하면 t3.medium)"
  type        = string
  default     = "t3.small"
}

variable "web_bucket_name" {
  description = "화면 버킷 이름 (tms-serving이 만든 것, 화면 배포 역할 권한 대상)"
  type        = string
  default     = "smokestack-tms-web-952900391026"
}

variable "github_repository" {
  description = "배포 역할을 받을 수 있는 GitHub 저장소 (owner/name). main 브랜치만"
  type        = string
  default     = "SungChul23/smokestack-guard"
}

variable "github_repository_immutable" {
  description = "같은 저장소의 변하지 않는 sub 형식 (owner@owner_id/name@repo_id). 저장소가 use_immutable_subject를 쓰면 GitHub가 이 형식으로 보낸다"
  type        = string
  default     = "SungChul23@143672987/smokestack-guard@1437820168"
}

variable "github_web_repository" {
  description = "화면 배포 역할을 받을 수 있는 GitHub 저장소 (owner/name, #94). main 브랜치만"
  type        = string
  default     = "SungChul23/smokestack-guard-web-v3"
}

variable "github_web_repository_immutable" {
  description = "같은 저장소의 변하지 않는 sub 형식 (owner@owner_id/name@repo_id). use_immutable_subject를 켜면 GitHub가 이 형식으로 보낸다"
  type        = string
  default     = "SungChul23@143672987/smokestack-guard-web-v3@1485815096"
}

variable "waf_enabled" {
  description = "ALB 앞 WAF(waf.tf). ALB가 켜져 있을 때만 만든다. 월 약 $10"
  type        = bool
  default     = true
}

variable "waf_agent_limit" {
  description = "WAF: 한 IP가 5분 동안 보낼 수 있는 에이전트 질문(POST /agent/*) 수. 앱 제한(사용자당 1분 5회 = 5분 25회)의 약 4명분"
  type        = number
  default     = 100
}

variable "waf_smoke_live_limit" {
  description = "WAF: 한 IP가 5분 동안 보낼 수 있는 CCTV 요청(/api/smoke-live/*) 수. 한 명이 5분 약 700회라 약 3명분"
  type        = number
  default     = 2000
}

variable "waf_all_limit" {
  description = "WAF: 한 IP가 5분 동안 보낼 수 있는 나머지 요청(CCTV 제외) 수. 평소 한 명이 5분 100회 안쪽"
  type        = number
  default     = 1000
}
