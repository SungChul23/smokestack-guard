variable "quick_admin_user_name" {
  description = "Quick 리소스 권한 주체가 될 Quick 사용자 이름(네임스페이스 default). 지금은 루트로 가입한 관리자(계정 ID와 같은 이름). 팀원 초대 때 IAM 사용자 관리자로 바꾼다 (020 research R11)"
  type        = string
  default     = "952900391026"
}

variable "data_source_enabled" {
  description = "Quick 데이터 소스·데이터셋·갱신 예약을 만들지. 비밀번호를 DB와 비밀에 넣고 Quick 콘솔에서 Secrets Manager 접근을 허용한 뒤 true로 바꾼다 (020 research R10, quickstart §1). 2026-12-02 켬 — false로 돌리면 데이터셋 9개가 지워진다"
  type        = bool
  default     = true
}

variable "db_instance_identifier" {
  description = "현황판이 읽는 RDS 인스턴스 (009 tms-database)"
  type        = string
  default     = "tms-db"
}

variable "db_name" {
  description = "현황판이 읽는 데이터베이스 이름"
  type        = string
  default     = "tms"
}

variable "db_reader_secret_name" {
  description = "현황판 읽기 전용 DB 계정(tms_ops_reader)의 Secrets Manager 비밀 이름. Terraform은 껍데기만 만들고 값({\"username\", \"password\"})은 사람이 넣는다 (020 research R3)"
  type        = string
  default     = "tms/ops-dashboard/db-reader"
}

variable "refresh_interval" {
  description = "RDS 데이터셋(모델·플랫폼) SPICE 증분 갱신 주기. Quick 값: MINUTE15·MINUTE30·HOURLY 등 (020 research R6)"
  type        = string
  default     = "MINUTE30"
}

variable "lookback_days" {
  description = "RDS 데이터셋 증분 갱신의 되돌아보기 기간(일). 60분 뒤 실제 값이 늦게 들어와 채점이 바뀌므로 2일 (020 research R6)"
  type        = number
  default     = 2
}

variable "raw_bucket_name" {
  description = "원본 버킷. 수집 Lambda가 reports/missing_rate/·silver2/_runs/를 읽기만 한다 (원칙 I)"
  type        = string
  default     = "smokestack-tms-raw-952900391026"
}

variable "ops_bucket_name" {
  description = "현황판 버킷(이 스택이 만든다). 수집 Lambda가 ops/<테이블>/dt=YYYY-MM-DD/part.jsonl에 쓰고, Athena 결과는 athena-results/ (020 research R12)"
  type        = string
  default     = "smokestack-tms-ops-952900391026"
}

variable "live_bucket_name" {
  description = "연기 라이브 기록 버킷(tms-smoke-live, 022). 수집 Lambda가 smoke-live/<camera>/runs·events를 읽기만 한다 (020 R16)"
  type        = string
  default     = "smokestack-vision-live-952900391026"
}

variable "smoke_cameras_param" {
  description = "연기 라이브 카메라 목록 SSM 설정 이름(String, tms-smoke-live가 씀). 카메라 → IVS 채널을 여기서 읽는다 (020 R16)"
  type        = string
  default     = "/tms/app/config/smoke-live-cameras"
}

variable "agent_log_group" {
  description = "에이전트 활동 기록이 남는 서버 로그 그룹(tms-app, 14일 보관). 수집 Lambda가 Logs Insights로 하루를 요약한다"
  type        = string
  default     = "/tms/app/agent"
}

variable "alert_topic_name" {
  description = "수집 Lambda 실패 알람을 보낼 운영 SNS 토픽"
  type        = string
  default     = "tms-collector-alerts"
}

variable "collect_schedule" {
  description = "수집 Lambda 예약(KST). 누락률 리포트(09:00)·Silver(03:00대)·계약 검사(03:30대) 뒤 (020 research R12)"
  type        = string
  default     = "cron(0 10 * * ? *)"
}

variable "state_machine_names" {
  description = "현황판 A 탭이 실행 기록을 요약할 상태 머신 (추론 019, Silver 008, RDS 적재 012)"
  type        = list(string)
  default     = ["tms-inference", "tms-silver2-ktms", "tms-dashboard-load"]
}

variable "quick_reader_user_names" {
  description = "Quick에 본인 IAM 사용자로 독자 등록할 수 있는 IAM 사용자 (팀원 tms-member + 멘토 tms-mentor)"
  type        = list(string)
  default     = ["de-ai-05", "de-ai-08", "de-ai-11", "de-ai-14", "tms_mentor"]
}
