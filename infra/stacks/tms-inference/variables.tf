variable "raw_bucket_name" {
  description = "원본 버킷 (tms_cleansys/ 읽기만)"
  type        = string
  default     = "smokestack-tms-raw-952900391026"
}

variable "results_bucket_name" {
  description = "추론 결과 버킷(이 스택이 만든다). gold/ 판정·예측·피처, state/, code/ (research R12)"
  type        = string
  default     = "smokestack-tms-inference-952900391026"
}

variable "model_bucket_name" {
  description = "E의 학습 결과(model.tar.gz)가 있는 버킷. 읽기만 한다(SageMaker 실행 역할)"
  type        = string
  default     = "sagemaker-ap-northeast-2-952900391026"
}

variable "features_retention_days" {
  description = "gold/features/ 보관 일수. 피처는 원본에서 다시 계산할 수 있다. 판정·예측은 지우지 않는다(FR-025)"
  type        = number
  default     = 90
}

variable "pandas_layer_arn" {
  description = "AWS SDK for pandas 관리형 레이어(Python 3.12) ARN. 012·010과 같은 값"
  type        = string
  default     = "arn:aws:lambda:ap-northeast-2:336392948345:layer:AWSSDKPandas-Python312:18"
}

variable "rules_layer_name" {
  description = "C의 규칙 패키지(src/smokestack_guard) 레이어 이름. tms-silver 스택이 만든 최신 버전을 쓴다(PR #61 추론용 피처 포함)"
  type        = string
  default     = "tms-smokestack-guard-rules"
}

variable "pg8000_layer_name" {
  description = "pg8000 레이어 이름. tms-dashboard-load 스택이 만든 최신 버전을 쓴다"
  type        = string
  default     = "tms-pg8000"
}

variable "alert_topic_name" {
  description = "실행 실패를 알릴 운영 SNS 토픽"
  type        = string
  default     = "tms-collector-alerts"
}

variable "alert_email" {
  description = "단계 변경 알림을 받을 이메일 주소 (파일에 쓰지 않고 TF_VAR_alert_email 환경 변수로 전달, 수집 스택과 같은 값)"
  type        = string
  sensitive   = true
}

variable "db_instance_identifier" {
  description = "결과를 저장할 RDS 인스턴스 (009 tms-database)"
  type        = string
  default     = "tms-db"
}

variable "feature_hours" {
  description = "피처 Lambda가 읽는 최근 수집 시각 범위(시간). 피처는 6칸(3시간)이 필요하고 1시간은 지연·누락 여유 (research R1)"
  type        = number
  default     = 4
}

variable "model_slots" {
  description = "슬롯별 model.tar.gz S3 경로. 빈 문자열이면 그 슬롯의 SageMaker 자원을 만들지 않고 호출하지 않는다. 흐름 확인용 모델은 채택이 아니다 (spec Assumptions)"
  type = object({
    nox_clf = string
    sox_clf = string
    nox_reg = string
    sox_reg = string
    # 2026-12-04 추가: 변화량 회귀(예측 기록·채점만, 판정에 쓰지 않음). 이름이 _reg로 끝나야 현황판이 회귀로 센다
    nox_delta_reg = string
    sox_delta_reg = string
  })
  # 2026-12-01 첫 엔드포인트 시험: sox_clf = S3-C (버전 3, partial-history-tw-v2 — SOx 부분 이력 지원),
  #                                nox_clf = N4.1-C (V4, K-TMS 실측만 학습, 6칸 완전 이력, 임계 0.389)
  # 2026-12-02 nox_clf 교체: N5.1-C (V5.1 CatBoost, K-TMS 실측만 학습, 임계 0.499). 추론 코드 v2(CatBoost 지원)·이미지 cb 필요. 운영 채택은 E와 정함
  # 2026-12-04 6슬롯(E 선정): 분류 N5.2-C·S5.1-C(CatBoost, S5.1-C는 sox-partial-v2 부분 이력), 직접 회귀 N6.3-R·S6.3-R(CatBoost),
  #                       변화량 회귀 N6.2-R·S6.2-R(LightGBM, 출력 + ratio_pct). 회귀 4개는 시험용. 추론 코드 v3·이미지 lgbm 필요
  # 2026-12-07 최종 운영(E #122·#123, 판정 규칙 v2): 분류 N5.2-C·S5.1-C, 대표 회귀 N6.2-R(nox_delta_reg)·S6.3-R(sox_reg).
  #                       N6.3-R(nox_reg)·S6.2-R(sox_delta_reg)은 끈다(엔드포인트 삭제). 학습 산출물은 그대로 둔다:
  #                       N6.3-R e-ml-training-6/N6.3-R/output/633227301491/…-2026-12-04-02-06-10-855/output/model.tar.gz
  #                       S6.2-R e-ml-training-6/S6.2-R/output/27adb43f6c6d/…-2026-12-04-01-41-39-740/output/model.tar.gz
  # 2026-12-11 sox_clf 교체(E 요청): S5.1-C(대만 학습, 운영 재현율 20~30%) → S8.1-C(V8.1 CatBoost, K-TMS 실측 학습, 임계 0.204).
  #                       피처·이력(sox-partial-v2)·catboost 버전이 S5.1-C와 같아 추론 코드·이미지는 그대로. 주말 지켜보고 나아지지 않으면 되돌린다:
  #                       S5.1-C e-ml-training-5/CatBoost/S5.1-C/02cca9e1d019/e-ml-v5-1-s5-1-c-02cca9e1d019-2026-12-02-04-40-38-312/output/model.tar.gz
  default = {
    nox_clf       = "s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-5/CatBoost/N5.2-C/98197efd0fe2/e-ml-v5-2-n5-2-c-98197efd0fe2-2026-12-02-05-52-09-122/output/model.tar.gz"
    sox_clf       = "s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-8/CatBoost/S8.1-C/22e332d7a270/e-ml-v8-1-s8-1-c-22e332d7a270-2026-12-11-01-39-17-337/output/model.tar.gz"
    nox_reg       = "" # 2026-12-07 끔(N6.3-R)
    sox_reg       = "s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-6/S6.3-R/output/68599bfc6997/e-ml-reg-cat-s6-3-r-68599bfc6997-2026-12-04-02-07-49-847/output/model.tar.gz"
    nox_delta_reg = "s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-6/N6.2-R/output/81555470b594/e-ml-reg-lgbm-n6-2-r-81555470b594-2026-12-04-01-40-43-420/output/model.tar.gz"
    sox_delta_reg = "" # 2026-12-07 끔(S6.2-R)
  }
}


variable "inference_code_uri" {
  description = "추론 코드 묶음 S3 경로(s3://<결과 버킷>/code/<버전>/sourcedir.tar.gz). E가 작성한다. 비면 SageMaker 자원을 하나도 만들지 않는다(엔드포인트는 추론 코드 없이 시작하지 못함). 고칠 때는 새 버전 경로로 바꾼다"
  type        = string
  default     = "s3://smokestack-tms-inference-952900391026/code/v3/sourcedir.tar.gz" # v3 = v2 + 변화량 변환(prediction_transform)·LightGBM·sox-partial-v2 판정(A가 2026-12-04, E 요청), requirements +lightgbm. 이전 메모: v2 = v1 + CatBoost 지원(model_fn 검사·SHAP, A가 2026-12-02 추가, E 확인 필요), requirements xgboost·catboost

  validation {
    condition     = var.inference_code_uri == "" || can(regex("^s3://[^/]+/code/[^/]+/sourcedir\\.tar\\.gz$", var.inference_code_uri))
    error_message = "inference_code_uri는 비우거나 s3://<결과 버킷>/code/<버전>/sourcedir.tar.gz 모양이어야 한다."
  }
}

variable "sklearn_image_uri" {
  description = "추론 컨테이너 이미지. AWS sklearn 1.9-0(학습과 같음)에 xgboost 3.4.1·catboost 1.2.10을 미리 넣은 우리 이미지(ecr.tf, serving-image/Dockerfile). 서버리스는 켜질 때 설치할 수 없다 (research R16)"
  type        = string
  default     = "952900391026.dkr.ecr.ap-northeast-2.amazonaws.com/tms-inference-serving:sklearn-1.9-0-xgb-3.4.1-cb-1.2.10-lgbm-4.6.0" # 2026-12-04 LightGBM 추가(사람이 빌드·푸시)
}

variable "serverless_memory_mb" {
  description = "서버리스 엔드포인트 메모리(MB): 1024·2048·3072·4096·5120·6144"
  type        = number
  default     = 2048
}

variable "serverless_max_concurrency" {
  description = "서버리스 엔드포인트 최대 동시 실행. 30분에 한 번 부르므로 1"
  type        = number
  default     = 1
}

variable "schedule_enabled" {
  description = "30분 예약(:20·:50) 실행 여부. 추론 코드·슬롯을 채우고 수동 실행으로 확인한 뒤 켠다 (quickstart §6). 2026-12-02 분류 2개(N5.1-C·S3-C)로 켬"
  type        = bool
  default     = true
}
