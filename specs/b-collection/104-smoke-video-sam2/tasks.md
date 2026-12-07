---
description: "104 굴뚝 연기 영상 분석 — SAM 2 마스크 시험과 Detection·Segmentation 학습 작업 목록"
---

# Tasks: 굴뚝 연기 영상 분석 — SAM 2 마스크 시험과 Detection·Segmentation 학습

**Input**: `specs/b-collection/104-smoke-video-sam2/` (spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: `pytest`를 쓴다(plan). **순수 함수**(라벨 파서, 박스 좌표 변환, 구간 판정, IoU, 샘플 선택의 재현성, CSV 열)는 구현 전에 테스트를 먼저 쓰고 실패를 확인한 뒤 구현한다. **SAM 2 추론, 육안 검수, 모델 학습**은 GPU·가중치·사람이 필요해 테스트가 아니라 [quickstart.md](quickstart.md)의 수동 검증으로 한다.

**Organization**: 사용자 스토리별 단계. **구현 순서는 원래 기획대로 Detection 베이스라인(US1)이 먼저**이고, SAM 2 시험(US2)은 US1과 독립이라 병행할 수 있다. US2의 결과(T044 판단 메모, T045 게이트)가 US3(Segmentation)의 진행 여부를 정한다. **이 spec의 최소 완료는 Phase 1~4(Detection 베이스라인 + 시험·판단)와 Phase 7의 PR 작업**이다.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 선행 작업이 없어 병렬 가능
- **[Story]**: US1(Detection 베이스라인), US2(SAM 2 시험), US3(Segmentation 학습)
- 🧑 표시는 **사람이 하는 작업**(실행, 검수, 확인, 팀 협의, push). 에이전트는 실행하지 않는다. 특히 `git push`·브랜치 작업은 사람이 한다(AGENTS.md).
- `[x]`는 이미 끝난 작업이다.

## 경로

- 코드 폴더: `smoke-video-analysis/` (이 문서의 상대 경로는 이 폴더 기준)
- 코드: `src/`(공용 순수 함수), `scripts/`(실행 스크립트), 테스트: `tests/`
- 데이터(커밋 안 함): `data/dfire`, `data/ijmond_seg`, `data/dfire_sam_sample`, `data/sam2_out`
- 결과 요약(커밋): `specs/b-collection/104-smoke-video-sam2/results/` — 계약은 [contracts/experiment-artifacts.md](contracts/experiment-artifacts.md)

---

## Phase 1: Setup · 선행 확인

**Purpose**: plan의 가정과 미확인 항목(research R1~R9)을 확인하고 기반을 준비한다.

- [x] T001 `smoke-video-analysis/` 폴더, `.gitignore`(`data/`, `weights/`, `runs/`, `overlay_out/` 제외), `README.md`, `scripts/overlay_ijmond.py`를 만든다.
- [x] T002 🧑 D-Fire와 IJmond를 `smoke-video-analysis/data/`에 둔다. 파일 수 확인: D-Fire train 17,221 / test 4,306, IJmond 원본 900 / 크롭 2,074.
- [x] T003 D-Fire 클래스 번호를 확인한다(0 = smoke, 1 = fire, 공식 분포와 직접 대조). research F2.
- [x] T004 IJmond 구조·카메라 분포·마스크 값(0/155/255)·제공 분할을 확인한다. research F5, F6.
- [x] T005 🧑 로컬 GPU를 확인했다(`nvidia-smi`): **NVIDIA GeForce RTX 3050 Ti Laptop, VRAM 4GB**, 드라이버 572.83(CUDA 12.8 지원). 현재 설치된 PyTorch는 **CPU 빌드**(`2.13.0+cpu`, `cuda.is_available() = False`)라서 GPU를 쓰려면 CUDA 빌드 설치가 필요하다. 결과를 research R3에 적었다.
- [x] T006 🧑 SAM 2 **공식 README(`facebookresearch/sam2`)**로 설치 방법, 박스 프롬프트 사용법, 모델 크기를 확인하고 research R1을 갱신한다. (T034, T042의 선행) (2026-11-30. 박스 인자 형식은 예제 노트북과 이미지 1장 실행으로 최종 확인)
- [ ] T007 🧑 D-Fire 공식 저장소의 `LICENSE`를 읽고 사용 조건·인용 방법을 research R6에 적는다.
- [ ] T008 🧑 **Ultralytics AGPL-3.0과 public 저장소 문제를 팀(A 포함)에 확인**하고 결과를 research R5에 적는다. **P1(Detection)·P3(Segmentation)의 학습 스크립트를 저장소에 커밋하기 전에 반드시 끝내야 한다.** (P2 SAM 2 시험은 Ultralytics를 쓰지 않아 영향 없음)
  - 2026-12-04 B 결정: 연구·학습 목적이므로 Ultralytics 유지, `smoke-video-analysis/LICENSE`(AGPL-3.0) 추가, 가중치는 GitHub Release로 공개, 웹 데모 소스 링크는 데모 때 추가. 팀(A)에는 PR 설명으로 알린 뒤 체크한다(research R5).
- [ ] T009 🧑 새 폴더 `smoke-video-analysis/`를 `.github/CODEOWNERS`에 담당자 한 줄로 추가한다(그 파일은 A 소관이라 PR 리뷰 필요).
- [x] T010 `smoke-video-analysis/requirements-dev.txt`에 `numpy`, `Pillow`, `pytest`를 적고 `smoke-video-analysis/tests/`, `smoke-video-analysis/src/` 폴더를 만든다. SAM 2·학습 의존성(`torch`, SAM 2, `ultralytics`)은 T006·T008 확인 후 별도 파일로 둔다.

**Checkpoint**: T005~T008은 SAM 2 시험(US2)의 일부 작업과 Detection(US1)·Segmentation(US3) 스크립트 커밋의 게이트다. T001~T004와 T010이 끝나면 Phase 2를 시작할 수 있다.

---

## Phase 2: Foundational (공용 순수 함수)

**Purpose**: P1~P3가 함께 쓰는 순수 함수와 CSV 열 정의. 테스트를 먼저 쓴다.

**⚠️ CRITICAL**: US1·US2·US3의 스크립트가 이 함수들을 쓴다.

### 테스트 먼저 (실패 확인)

- [x] T011 [P] `tests/test_labels.py`: YOLO 라벨 한 줄/여러 줄 파싱, 빈 파일, 필드 수가 5가 아닌 줄을 건너뜀을 검증한다.
- [x] T012 [P] `tests/test_boxes.py`: 정규화 `(cx, cy, w, h)` → 픽셀 `(x1, y1, x2, y2)` 변환, 이미지 경계 밖으로 나가는 좌표 자르기, 면적비 계산을 검증한다.
- [x] T013 [P] `tests/test_bins.py`: 면적비 구간 판정을 경계값(0.00, 0.0099, 0.01, 0.0999, 0.10, 1.0)으로 검증한다(small < 0.01 ≤ medium < 0.10 ≤ large).
- [x] T014 [P] `tests/test_metrics.py`: 이진 마스크 IoU(완전 일치 1.0, 겹침 없음 0.0, 일부 겹침, 둘 다 빈 마스크의 처리)를 검증한다.
- [x] T015 [P] `tests/test_schema.py`: CSV 열 상수가 [contracts/experiment-artifacts.md](contracts/experiment-artifacts.md)의 열과 순서까지 같은지 검증한다.

### 구현

- [x] T016 [P] `src/labels.py`: YOLO 라벨 파서 `read_label(path)` → `[(cls, cx, cy, w, h), ...]`. T011이 통과해야 한다.
- [x] T017 [P] `src/boxes.py`: 정규화 → 픽셀 변환, 면적비. T012가 통과해야 한다.
- [x] T018 [P] `src/bins.py`: 면적비 → 구간 이름. 경계값은 상수로 한곳에 둔다. T013이 통과해야 한다.
- [x] T019 [P] `src/metrics.py`: 이진 마스크 IoU. T014가 통과해야 한다.
- [x] T020 `src/schema.py`: 계약의 CSV 열 상수(`sample_list`, `masks_info`, `review`, `iou_ijmond`, `experiments`). T015가 통과해야 한다.
- [ ] T021 `specs/b-collection/104-smoke-video-sam2/results/` 폴더와 한 줄 안내 `README.md`를 만든다(여기에는 CSV 요약과 판단 메모만 커밋, 이미지·마스크 금지).

**Checkpoint**: 모든 `tests/`가 통과한다. 이제 사용자 스토리를 시작할 수 있다.

---

## Phase 3: User Story 1 - 연기 Detection 베이스라인을 만든다 (Priority: P1) 🎯 MVP

**Goal**: D-Fire 연기 박스(클래스 0)로 Detection 베이스라인을 만든다.

**Independent Test**: `experiments.csv`의 지표와 학습 조건만으로 같은 조건의 재학습 결과를 비교할 수 있다(quickstart 시나리오 1).

**주의**: US2(SAM 2 시험)와 독립이라 병행할 수 있다. 단 **T008(Ultralytics 라이선스 확인)이 끝나기 전에는 이 단계의 학습 스크립트를 저장소에 커밋하지 않는다.** 이 단계가 원래 기획 순서상 가장 먼저 구현하는 단계다.

- [x] T022 🧑 [US1] D-Fire 파일명 규칙을 확인했다(2026-11-23, research R4): 접두어 `WEB`·`AoF`·`PublicDataset`, train/test는 번호 구간으로 나뉜 것으로 보이고 `AoF`는 번호가 영상 순서를 반영한다. **검증 분할은 접두어별 번호 범위의 10개 위치에서 같은 크기 블록(합쳐서 약 10%)을 떼는 방식(`blocks10`)으로 정한다**(뒤쪽 10% 방식은 검증의 연기 이미지 비율이 96%라 폐기, research R4). `WEB`의 train/test 중복은 미확인.
- [x] T023 [P] [US1] `tests/test_prepare_detect.py`: 클래스 0(smoke)만 남기고 클래스 1(fire) 라벨 행을 제거하는지, 불꽃만 있어 연기 박스가 없는 이미지는 제외하고 연기·불꽃이 모두 없는 이미지는 빈 라벨로 유지하는지, 같은 블록의 이미지가 train과 val에 나뉘지 않는지, 검증 블록이 접두어 번호 범위 전체에 퍼져 있는지, 분할 후 학습·검증의 연기 이미지 비율 차이가 5%p 이내인지 검증한다.
- [x] T024 [US1] `scripts/prepare_yolo_dataset.py`(detect 모드): D-Fire를 smoke 단일 클래스의 학습 형식으로 구성하고 검증 분할 방식을 기록한다. **분할 비율은 약 7:1:2다(validation은 `val_ratio=0.10` 인자, D-Fire test는 변경 없이 유지).** **불꽃만 있는 이미지(1,164장)는 제외하고 연기·불꽃 모두 없는 이미지(9,838장)는 유지한다(우선 결정).** 제외·유지 개수를 로그와 `experiments.csv`의 `note`에 남긴다. T023이 통과해야 한다.
- [x] T025 🧑 [US1] 데이터 구성을 실행하고 분할 방식을 `experiments.csv`의 `split_rule`에 적는다. (D01, D02의 `blocks10`)
- [x] T026 [US1] `scripts/train_detect.py`: YOLO11n Detection 학습·평가 실행 스크립트(경로·seed·모델은 인자). **T008 확인 후 커밋.** 입출력 경로는 로컬과 S3 모두 쓸 수 있게 인자로 받는다(plan D12). (작성 완료, 커밋은 T008 대기)
- [x] T027 🧑 [US1] 학습·평가를 실행한다(로컬 GPU 유무에 따라, 없으면 SageMaker 이전 후). 결과를 `results/experiments.csv`에 기록한다. **"D-Fire 점수는 참고값이며 굴뚝 도메인 성능이 아니다"를 `note`에 명시한다.** (quickstart 시나리오 1, FR-007, SC-001)

**Checkpoint**: Detection 베이스라인의 지표와 조건이 기록되어 있다. (D01, D02 완료)

### Phase 3a (추가, 2026-11-24~30): IJmond 평가와 파인튜닝

처음 작업 목록에 없던 작업이다. D-Fire 베이스라인(D02)이 IJmond에서 거의 동작하지 않아(D03) 굴뚝 도메인 파인튜닝을 먼저 했다. 결과는 `results/experiments.csv`(D03~D10)와 `results/decision-memo.md`에 있다.

- [x] T027a [US1] IJmond를 Detection 평가 형식으로 변환한다: `src/ijmond_eval.py`, `scripts/prepare_ijmond_eval.py`, `tests/test_ijmond_eval.py`. 겹치는 박스는 합친다(1209 → 1168). (D03)
- [x] T027b [US1] kooks_2를 촬영일 단위로 학습/검증으로 나눠 파인튜닝한다: `src/ijmond_split.py`, `scripts/split_ijmond_finetune.py`, `tests/test_ijmond_split.py`. (D04)
- [x] T027c [US1] D-Fire의 연기 없는 이미지를 학습에 추가한다: `src/negatives.py`, `scripts/add_negatives.py`, `scripts/make_bg_list.py`, `tests/test_negatives.py`. **현재 채택 모델 D05.** (D05)
- [x] T027d [US1] 평가 스크립트: `src/detect_eval.py`, `scripts/eval_detect.py`, `tests/test_detect_eval.py`. IoU 0.3/0.5 재현율·정밀도, 이미지 재현율, D-Fire 연기 없는 이미지 오경보를 낸다. **Ultralytics 사용, T008 확인 후 커밋.**
- [x] T027e 🧑 [US1] kooks_1을 촬영일 단위로 나누고(`scripts/split_kooks1_val.py`) kooks_1_val에서 타일 추론과 1280 재학습을 사전 기준으로 판정해 둘 다 불채택, conf를 0.15로 다시 고른 뒤 heldout_v2로 한 번 확인한다. 비교 스크립트는 작업용이라 저장소에 넣지 않았다. (D06~D08, 메모 1절)
- [x] T027f [US1] 겹치는 박스 합치기가 굴뚝 위 연기 미검출의 원인인지 점검한다. 원인이 아니어서 재학습하지 않는다. (D09, 메모 2절)

---

## Phase 4: User Story 2 - 소량 시험으로 "D-Fire 박스 → SAM 2 마스크"가 쓸 만한지 판단한다 (Priority: P2)

**Goal**: 샘플 100장에 마스크를 만들고 검수·일치도를 거쳐 "진행/변경"을 판단한다.

**Independent Test**: 샘플 목록, 마스크 지표, 검수 결과, 일치도 통계, 판단 메모만으로 다음 방향을 결정할 수 있다([quickstart.md](quickstart.md) 시나리오 2~6).

### 샘플 추출

- [x] T028 [P] [US2] `tests/test_sampling.py`: 같은 seed·설정이면 같은 목록, 구간별 개수가 35/35/30, 모든 샘플에 연기 박스가 1개 이상, 불꽃 동반·박스 2개 이상이 구간마다 포함됨을 검증한다. 합성한 작은 라벨 폴더로 검증한다(D-Fire 원본 없이 동작).
- [x] T029 [US2] `scripts/sample_dfire.py`: D-Fire의 연기 박스 이미지에서 구간별 샘플을 추출하고 이미지·라벨을 `data/dfire_sam_sample/`로 복사, `sample_list.csv`를 쓴다. 사용자가 직접 작성하고 있는 파일이며, 설계는 plan D1·D2, 사용 함수는 T016·T018이다. T028가 통과해야 한다.
- [x] T030 🧑 [US2] (2026-12-01, seed 42 두 번 실행 일치. 100장 = small 35 / medium 35 / large 30, 연기 박스 130개) 같은 seed로 두 번 실행해 `sample_list.csv`의 `file` 열이 같은지 확인하고 `results/sample_list.csv`로 둔다. (quickstart 시나리오 2, SC-002)

### 판단 기준 (결과를 보기 전에)

- [x] T031 🧑 [US2] (2026-12-01, 메모 4절) `results/decision-memo.md`의 **"기준(결과 확인 전)"** 절에 판단 기준 표를 먼저 쓴다(기획서 §4.2.2, 숫자는 초기값). **T037 검수와 T042 일치도 결과를 보기 전에 끝낸다.** (FR-005, plan D8)

### 마스크 생성

- [x] T032 [P] [US2] `tests/test_maskstats.py`: 마스크의 이미지 대비 면적비, 박스 대비 면적비, 연결 조각 수 계산을 작은 배열로 검증한다.
- [x] T033 [US2] `src/maskstats.py`: 마스크 면적비, 박스 대비 비, 연결 조각 수. T032이 통과해야 한다.
- [x] T034 [US2] `scripts/gen_masks_sam2.py`: 샘플의 연기 박스(클래스 0)를 픽셀 좌표로 바꿔 SAM 2에 입력하고, 박스당 마스크 PNG(`<샘플 stem>_box<번호>.png`, 값 0/255)와 `masks_info.csv`를 쓴다. 모델 이름·크기를 열에 기록한다. **T006(공식 사용법 확인) 후 작성**한다. T017, T020, T033을 쓴다.
- [x] T035 🧑 [US2] 샘플 100장으로 실행해 `data/sam2_out/`과 `results/masks_info.csv`를 만든다. **이미지 1장으로 먼저 동작을 확인**하고, 처리 시간을 측정해 research R3·plan Performance Goals에 되돌려 적는다. (quickstart 시나리오 3, SC-003) (2026-12-01. 마스크 130개, 박스당 중앙값 0.10초)

### 검수

- [x] T036 [US2] `scripts/overlay_dfire_masks.py`: 샘플 이미지 위에 박스 윤곽과 마스크를 겹친 시트를 만든다(`overlay_ijmond.py`와 같은 방식). 연기 박스 좌표는 T017을 쓴다. (2026-12-01. 시트 17장, 박스마다 [원본 | 마스크 겹침])
- [x] T037 🧑 [US2] 겹침 시트를 보며 박스마다 `verdict`(ok/maybe/fail), `fail_type`, `steam`(**흰 수증기는 연기로 보지 않는다**, 마스크가 수증기를 연기로 포함했는지 기록)을 기록해 `results/review.csv`를 만든다. **T031 이후에 한다.** (quickstart 시나리오 4, FR-003) (2026-12-01. AI가 1차 판정하고 사람이 시트와 대조해 수정 없이 확인. 불꽃을 칠한 마스크는 `배경 혼입`으로 판정)
- [x] T038 [P] [US2] `tests/test_review_summary.py`: 박스 크기 구간별 `ok` 비율 집계(빈 구간 처리 포함)를 검증한다.
- [x] T039 [US2] `scripts/summarize_review.py`: `review.csv`에서 구간별 `ok`/`maybe`/`fail` 개수와 비율을 계산한다. T038가 통과해야 한다. (SC-004) (2026-12-01. 전체 ok 53.1%, small 51.1% / medium 56.9% / large 50.0%. 집계 함수는 `src/review_summary.py`)

### IJmond 일치도

- [x] T040 [P] [US2] `tests/test_ijmond.py`: IJmond 파일명에서 카메라 추출(`kooks_1`, `kooks_2`, `hoogovens_6_7`), 정답 마스크(255+155 합침) → 이진화, 이진 마스크 → 외접 박스 추출을 검증한다. (2026-12-01. 카메라 추출은 기존 `src/ijmond_eval.camera_of`와 그 테스트를 재사용. 옅은 연기 비율, 크롭 샘플링 `pick_crops` 테스트 추가)
- [x] T041 [US2] `src/ijmond.py`: 카메라 추출, 정답 이진화, 박스 추출(`box_source` 방식을 열에 기록). 같은 원본에서 나온 원본·크롭이 같은 분할에 배정되도록 원본 식별자 추출도 포함한다. T040가 통과해야 한다.
- [x] T042 [US2] `scripts/eval_sam2_ijmond.py`: 연기 있는 IJmond 크롭에서 카메라가 섞이도록 100~200장을 뽑아 정답 박스로 SAM 2 마스크를 만들고 `iou_ijmond.csv`를 쓴다. 카메라별 평균·중앙값 IoU를 출력한다. **T006 후 작성.** T019, T041를 쓴다. (2026-12-01. 연기 100픽셀 이상 크롭 1,100장 중 원본마다 1장·카메라마다 최대 70장 → 149장(hoogovens 9 / kooks_1 70 / kooks_2 70). 박스는 정답 전체의 외접 박스(`gt_bbox_all`). IoU 중앙값 전체 0.823, hoogovens 0.854 / kooks_1 0.831 / kooks_2 0.802. 0.7 미만 30장)
- [x] T043 🧑 [US2] 실행하고 낮은 IoU 샘플의 `cause`(`label_missing`/`ambiguous_edge`/`sam_fail`)를 눈으로 분류한다. IJmond 정답이 SAM 기반이고 일부 연기가 미라벨이라 **IoU만으로 결론짓지 않는다.** (quickstart 시나리오 5, FR-004, SC-005) (2026-12-01. IoU 0.7 미만 30장, 시트 `scripts/overlay_ijmond_iou.py`. AI 1차 분류 후 사람이 수정 없이 확정: ambiguous_edge 22 / sam_fail 7 / label_missing 1. sam_fail은 모두 박스 하나에 덩어리 여러 개)

### 판단

- [x] T044 🧑 [US2] 검수 결과(T039)와 일치도(T043)를 T031의 기준 표에 대입해 `results/decision-memo.md`의 "결과"·"결정"(`go`/`change`) 절을 쓴다. 기준 숫자를 조정했다면 조정 이력을 남긴다(한 번만). (quickstart 시나리오 6, SC-006) (2026-12-01, 메모 4절. 1차 결과는 "그 사이" → 재시도 한 번. 기준 숫자 조정 없음)
- [x] T044a 🧑 [US2] **재시도(한 번만)**: `gen_masks_sam2.py`에 fire 박스 negative point 옵션을 추가하고 tiny/small로 같은 100장 마스크를 다시 만들어(`data/sam2_out_v2/`) 같은 기준으로 검수한 뒤, 메모 4절에 1차와 나란히 결과를 추가한다. (메모 4절 "재시도 계획") (2026-12-01. `--neg-fire`, `src/boxes.fire_points`. tiny 52.3% / small 53.8%로 개선 없음)
- [x] T045 🧑 [US2] **게이트**: `go`이면 US3로 진행한다. `change`이면 계획 변경 내용을 기획서·plan에 반영하고 P2(SAM 2 시험)를 다시 하거나 US3의 구성을 바꾼다. (2026-12-01. **`change`**: IJmond 주 데이터, IJmond 단독 기준선 먼저. D-Fire SAM 2 마스크는 비교 실험 재료. 메모 4절 "결정". 기획서·plan 반영은 남음)

**Checkpoint**: US2(SAM 2 시험)가 끝나면 D-Fire 마스크를 학습에 쓸지에 대한 근거 있는 결정이 있다.

---

## Phase 5: User Story 3 - 굴뚝 연기를 윤곽 단위로 구분하는 Segmentation 모델을 학습한다 (Priority: P3)

**Goal**: D-Fire(SAM 2 마스크) 사전 학습과 IJmond 파인튜닝을 하고, 순차/혼합/단독을 같은 조건으로 비교한다.

**Independent Test**: 세 학습 방식의 결과가 같은 분할·지표·기준선으로 정리된 표만으로 어느 방식이 나은지 판단할 수 있다(quickstart 시나리오 7).

**게이트**: T045가 `go`일 때만 시작한다. T008(라이선스 확인)이 끝나야 학습 스크립트를 커밋한다.

**2026-12-01 변경(T045 `change`)**: US3는 진행하되 구성을 바꾼다. IJmond를 주 데이터로 하고 **IJmond 단독 기준선(T052a)을 먼저** 만든다. D-Fire SAM 2 마스크(T050)는 검증된 정답이 아니라 비교 실험 재료다. T054의 비교 후보는 (1) IJmond 단독 (2) D-Fire 마스크 사전 학습 → IJmond (3) D-Fire + IJmond 혼합 (4) D05 Detection 가중치에서 시작 → IJmond, 기준으로 (5) 학습 없는 D05 박스 → SAM 2. 분할은 Detection과 같은 IJmond 목록(`ft_train`/`ft_val`, 선택용 `kooks_1_val`, 최종 1회 `heldout_v2`)을 쓴다. T047(라벨 없는 연기 방침)이 정해지기 전의 기준선은 (c) 그대로 사용으로 하고 결과 해석에 적는다.

- [x] T052a [US3] (2026-12-01. S01: kooks_1_val Mask mAP50 0.453, ft_val 0.826. 같은 정답에서 D05 박스 성능과 거의 같음(S01b)) IJmond 단독 기준선: IJmond 정답 마스크 → YOLO 폴리곤 라벨(`src/seg_labels.py`, `tests/test_seg_labels.py`, `scripts/prepare_seg_dataset.py`)을 만들고 yolo11n-seg.pt에서 학습해 `kooks_1_val`로 평가, `results/experiments.csv`에 S01로 기록한다.

### P3-0: IJmond 미라벨 처리 (파인튜닝 전)

- [ ] T046 🧑 [US3] (수증기 부분 완료, 라벨 없는 연기는 진행 중) 수증기 검토 시트(`scripts/make_steam_review.py`, 썸네일 페이지 + CSV)로 IJmond 원본에서 **흰 수증기가 보이는 이미지**와 **라벨 없는 연기(회색·갈색)가 보이는 이미지**를 표시하고 카메라별로 집계한다. 수증기는 정의 B에 따라 보충 라벨링하지 않고, 수증기 있음 목록은 T047a에 쓴다. 기획서 §4.2의 관찰 항목에 수치를 반영한다. (spec 가정, plan D7)
- [ ] T047 🧑 [US3] T046의 라벨 없는 연기 결과로 처리 방침을 정한다: (a) 해당 이미지를 학습에서 제외 (b) 보충 라벨링 (c) 그대로 사용하고 결과 해석에 반영. 결과를 `results/decision-memo.md`에 추가한다.
- [x] T047a 🧑 [US3] (이미지 단위 완료: 6.2%로 기준 미달, 재검토 조건 충족. 영상 단위는 새 수증기 영상 대기. D10, 메모 3절) **수증기 오경보 평가**(spec FR-013): 기준을 먼저 `results/decision-memo.md`에 적은 뒤, T046의 수증기 있음 이미지에서 수증기 위 예측 박스가 나온 이미지 비율과, 수증기만 나오는 영상의 연기 이벤트 수를 채택 모델(현재 D05, conf 0.15)로 잰다. 기준을 넘으면 spec Q4의 재검토 조건에 따라 2클래스를 다시 검토한다.

### D-Fire 마스크 대량 생성

- [ ] T048 [P] [US3] `tests/test_filter_masks.py`: 마스크/박스 면적비 이상치와 조각 수 기준으로 마스크를 걸러내는 규칙을 검증한다(기준값은 파라미터).
- [ ] T049 [US3] `scripts/filter_masks.py`: `masks_info.csv`의 지표로 저품질 마스크를 거른다. **기준값은 T039(구간별 검수 결과)와 `masks_info.csv` 분포를 보고 정한다.** T048이 통과해야 한다.
- [ ] T050 🧑 [US3] D-Fire 전체 연기 박스(11,865개)에 T034 스크립트로 마스크를 만든다. T035에서 측정한 처리량으로 실행 환경(로컬/SageMaker)을 정한다. SageMaker는 T056 이후.

### 학습 데이터 구성과 학습

- [ ] T051 [P] [US3] `tests/test_prepare_seg.py`: 마스크 → 학습용 폴리곤 라벨 변환, IJmond를 카메라 단위로 학습/검증 분할(같은 카메라가 양쪽에 섞이지 않음), 원본과 크롭이 같은 분할에 배정됨을 검증한다.
- [ ] T052 [US3] `scripts/prepare_yolo_dataset.py`(seg 모드): 학습 구성 세 가지(`dfire_sam2→ijmond`, `dfire+ijmond`, `ijmond`)의 데이터셋을 만든다. T047의 미라벨 방침을 적용한다. T051이 통과해야 한다.
- [ ] T053 [US3] `scripts/train_segment.py`: YOLO11n Segmentation 사전 학습·파인튜닝 실행 스크립트. **T008 확인 후 커밋.**
- [x] T054 🧑 [US3] (2026-12-03. S01~S05 kooks_1_val Mask mAP50 0.453 / 0.404 / 0.469 / 0.441 / 0.443, 기준 +0.03을 넘은 후보 없음 → S01 채택. heldout_v2 0.655(S06)) 순차/혼합/IJmond 단독을 **같은 분할(카메라 단위)·같은 지표·같은 기준선**으로 학습·평가해 `results/experiments.csv`에 기록한다. (FR-007)
- [x] T055 🧑 [US3] (2026-12-03. 메모 4절 "학습 후보 비교 결과", "2단계 기준 결과와 Segmentation 결정") 비교표와 결론을 `results/decision-memo.md`에 추가한다. IJmond의 카메라 편중(학습은 `kooks_2` 1대)과 일반화 한계를 함께 적는다. (quickstart 시나리오 7, SC-007)

**Checkpoint**: 세 학습 방식의 비교 결과와 근거가 있다.

---

## Phase 6: SageMaker 이전 설계 (P4)

**Purpose**: 로컬 검증이 안정된 뒤 학습을 SageMaker Training Job으로 옮길 구조를 정의한다. **이 단계는 AWS 리소스를 만들지 않는다.**

- [ ] T056 🧑 A와 협의해 SageMaker 학습에 쓸 GPU 쿼터·리전·월 예산 상한을 확인하고 research R9를 갱신한다.
- [ ] T057 `smoke-video-analysis/docs/sagemaker-transfer.md`: 스크립트 입출력(데이터·가중치의 S3 경로 규칙), Training Job 진입점 구조, 필요한 IAM 권한 목록과 이유, 예상 비용을 정리한다(설계 문서, 리소스 생성 없음).
- [ ] T058 🧑 리소스 정의가 필요하면 **별도 plan**에서 Terraform으로 한다(`plan` 결과를 사람이 확인하고 `apply`는 사람이 실행한다. 에이전트는 실행하지 않는다).

---

## Phase 7: Polish · PR

**Purpose**: 문서 정리와 저장소 점검.

- [ ] T059 `specs/b-collection/104-smoke-video-sam2/results/DATASETS.md`: 사용한 데이터셋의 출처, 라이선스(IJmond CC BY 4.0, D-Fire는 T007 확인 결과), 인용 방법, 내려받는 방법을 기록한다. (FR-010)
- [ ] T060 `smoke-video-analysis/README.md`와 `docs/`의 두 문서를 최종 결정(판단 메모 결과)에 맞게 갱신한다. 작업 중 다른 위치에 만든 복사본이 있으면 저장소 쪽이 기준임을 정리한다.
- [ ] T061 🧑 `git status`로 `data/`, `weights/`, `runs/`, 마스크·이미지 파일이 추적되지 않는지, CSV에 비밀값과 이미지가 없는지 확인한다. (quickstart의 저장소 점검, SC-008)
- [ ] T062 🧑 PR 설명을 쓴다. 포함: 이 기능의 범위(시험·학습, 후속 spec 분리), **영상 분석이 팀 범위에 속하는지 합의 확인 요청(spec Q1)**, Ultralytics 라이선스 확인 결과(T008), 새 폴더 CODEOWNERS(T009), `Closes #81`.
- [ ] T063 🧑 브랜치 push와 PR 생성은 사람이 한다. (AGENTS.md: 에이전트는 `git push` 금지)

---

## Dependencies & Execution Order

### 단계 의존

```
Phase 1 (Setup) ──→ Phase 2 (Foundational) ──→ Phase 3 (US1 Detection) ──(T008 확인 후 커밋)
                                          └──→ Phase 4 (US2 SAM 2 시험) ──→ [T045 게이트] ──→ Phase 5 (US3)
                                                                                         ↑ T008 확인 후 커밋
Phase 6 (SageMaker 설계) ← US3 환경 결정 시
Phase 7 (Polish) ← 모든 단계 끝난 뒤
```

- **Phase 1의 T006**이 끝나야 T034, T042(SAM 2 스크립트)을 쓴다.
- **T031(판단 기준)는 T037, T043(결과 확인) 전에** 끝낸다(FR-005).
- **T008(라이선스 확인)** 은 T026, T053(Ultralytics 스크립트) 커밋의 선행이다. P2(T028~T045, SAM 2 시험)에는 영향이 없다.
- **T045(`go`)** 가 US3 진행의 게이트이다. `change`이면 US3의 구성과 비중이 바뀐다.
- US1(Detection)과 US2(SAM 2 시험)는 서로 독립이다. 결과 해석(D-Fire 점수는 참고값)은 US2의 판단과 함께 읽는다.

### 단계 안의 순서

- 테스트(T011~T015, T028, T032, T038, T040, T023, T048, T051)를 먼저 쓰고 **실패를 확인한 뒤** 구현한다.
- 순수 함수(`src/`) → 스크립트(`scripts/`) → 사람이 하는 실행(🧑) 순서다.

### 병렬 예시

- Phase 2의 테스트 T011~T015는 서로 다른 파일이라 동시에 쓸 수 있다. 구현 T016~T019도 서로 독립이다.
- Phase 1에서 사람이 하는 확인(T005, T007, T008, T009)은 서로 독립이라 동시에 진행한다.
- US2의 T032·T038·T040(테스트 작성)는 서로 독립이다. US2의 IJmond 일치도(T040~T043)는 D-Fire 샘플링(T028~T030)과 독립이라 병렬 진행이 가능하다(둘 다 T006 이후 SAM 2가 필요한 부분만 대기).
- US1(T022~T027, Detection)은 US2(T028~T045, SAM 2 시험)와 병렬로 진행할 수 있고, 원래 기획 순서대로 Detection을 먼저 시작한다.

---

## Implementation Strategy

### 먼저 만들 것 (원래 기획 순서)

1. Phase 1 → Phase 2 → **Phase 3(US1 Detection 베이스라인)**을 먼저 끝낸다. 박스 라벨만으로 바로 가능하고 이후 비교의 기준선이 된다.
2. **Phase 4(US2 SAM 2 시험)**는 US1과 독립이라 병행할 수 있다. 끝나면 **멈추고 판단한다**(T045). D-Fire 마스크를 학습에 쓸지에 대한 근거가 이 단계의 산출물이다.
3. 여기까지(Phase 1~4)가 이 spec이 약속하는 최소 범위다. 대량 작업과 Segmentation 학습은 판단 결과에 달려 있다.

### 점진 확장

1. US2 판단이 `go` → US3(P3-0 → 마스크 대량 생성 → 학습 → 비교)
2. 로컬 검증이 안정되면 Phase 6으로 SageMaker 이전을 설계한다.
3. Ultralytics를 쓰는 스크립트(US1의 T026, US3의 T053)는 라이선스 확인(T008) 후 커밋한다.

### 완료 범위

- **이 spec의 최소 완료**: Phase 1~4(Detection 베이스라인 + 시험과 판단) + Phase 7의 T059~T063.
- Phase 5~6(Segmentation, SageMaker 설계)은 판단 결과와 라이선스 확인에 따라 같은 PR 또는 후속 PR로 나눈다. PR 설명에 후속 과제로 적는다.

## Notes

- 2026-11-30 기준: US1(Detection)과 Phase 3a(IJmond 파인튜닝) 완료, US2(SAM 2 시험)는 시작 전. Phase 2의 T012~T014, T017~T019(박스 변환·구간·마스크 IoU)는 US2에서 필요할 때 만든다.
- 영상 분석 코드(`src/temporal.py`, `src/video_pipeline.py`, `src/synth_video.py`, `scripts/analyze_video.py`, `scripts/make_synth_video.py`와 테스트)는 이 spec 범위 밖(영상 시계열 분석)이라 **후속 spec 105**에서 다룬다. 지금은 같은 폴더에 있다.
- 수증기 검토와 오경보 평가 코드(`src/review_sheet.py`, `src/steam_fp.py`, `scripts/make_steam_review.py`, `scripts/eval_steam_fp.py`와 테스트)는 T046·T047a에 쓴다.
- 일정 추정은 하지 않았다(처리량, 사람 검수 시간이 미확인).
- 영상 시계열 분석, AI Agent 연결, 자체 굴뚝 영상 촬영·라벨링은 후속 spec이다.
