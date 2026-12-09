# Implementation Plan: 굴뚝 연기 영상 분석 — SAM 2 마스크 시험과 Detection·Segmentation 학습

**Branch**: `81-b-d-fire-ijmond-sam-2-시험-및-yolo-학습` | **Date**: 2026-11-23 | **Spec**: [spec.md](spec.md) | **Issue**: #81

**Input**: Feature specification from `specs/b-collection/104-smoke-video-sam2/spec.md`

## Summary

D-Fire(박스 라벨, 화재·산불 연기 중심)에 **SAM 2로 마스크를 붙여 Segmentation 사전 학습에 쓰고**, IJmond(굴뚝 연기 마스크)로 굴뚝 도메인에 맞추는 구조(기획서 v0.8)가 쓸 만한지 **먼저 소량(100장)으로 시험**한 뒤 학습으로 넘어간다. 시험 결과는 **결과를 보기 전에 정해 둔 기준 표**에 대입해 "진행 / 계획 변경"을 판단한다(spec FR-005).

구현은 네 단계다. 모든 단계는 **로컬에서 먼저 검증**하고(spec Q3), 안정된 뒤 SageMaker Training Job으로 옮긴다.

1. **P1 Detection 베이스라인(US1)**: D-Fire 연기 박스(클래스 0)로 YOLO11n 학습·평가 (기획 순서상 가장 먼저)
2. **P2 시험(US2)**: D-Fire 샘플 100장 추출 → SAM 2 마스크 생성 → 육안 검수 → IJmond 기준 일치도(IoU) → 판단 메모 (P1과 독립, 병행 가능)
3. **P3 Segmentation 학습(US3)**: D-Fire(SAM 2 마스크) 사전 학습 → IJmond 파인튜닝, 순차/혼합/단독 비교
4. **P4 SageMaker 이전 설계**: 로컬 스크립트를 Training Job으로 옮기는 구조를 정의한다(AWS 리소스 생성은 이 plan 밖, A와 협의한 별도 plan)

이 plan은 **AWS 리소스를 만들지 않는다.** 코드는 저장소 루트의 새 폴더 `smoke-video-analysis/`에 두고, 외부 데이터셋과 학습 결과물은 저장소에 올리지 않는다(public 저장소, spec FR-009). 영상 시계열 분석, AI Agent 연결, 자체 굴뚝 영상 촬영·라벨링은 후속 spec이다.

## Technical Context

**Language/Version**: Python 3.11 이상(로컬 3.13.2 확인). 라이브러리 호환(PyTorch, SAM 2, Ultralytics)은 착수 시 확인한다.

**Primary Dependencies**: 샘플링·검수·지표 스크립트는 `numpy`, `Pillow`만 쓴다(이미 `overlay_ijmond.py`가 이 둘만 씀). **신규(Complexity Tracking)**: SAM 2 실행용 `torch`와 SAM 2 공식 패키지, 학습용 `ultralytics`. 각 설치 방법은 공식 문서 기준으로 착수 시 확인한다(research.md R1, R2).

**Storage**: 로컬 파일. 데이터셋은 `smoke-video-analysis/data/`(저장소의 `.gitignore`로 제외), 결과 CSV와 판단 메모는 샘플·지표 요약만 저장소에 커밋한다. S3는 P4(SageMaker 이전) 이후.

**Testing**: `pytest`. 순수 함수(박스 좌표 변환, 면적 구간 판정, IoU 계산, 샘플 선택의 재현성, CSV 형식)를 단위 테스트한다. SAM 2 추론과 YOLO 학습은 GPU·모델 가중치가 필요한 **수동 검증**(quickstart.md)으로 분리한다.

**Target Platform**: 개발자 로컬(Windows 11), GPU는 **NVIDIA GeForce RTX 3050 Ti Laptop(VRAM 4GB)**. 현재 PyTorch는 CPU 빌드라 CUDA 빌드 설치가 필요하다(research R3). 시험(100장)과 Detection 소규모 학습은 로컬 GPU로 시도하고, VRAM이 부족하면 그 단계만 외부 GPU 환경을 검토한다. 본 학습은 SageMaker로 옮긴다(P4).

**Project Type**: 단일 프로젝트(스크립트 + 공용 모듈). 서비스·API 없음.

**Performance Goals**: 샘플 추출은 라벨 약 2만 개 스캔이 1~2분(실측). SAM 2 마스크 생성은 로컬 GPU에서 **박스당 중앙값 0.10초**(SAM 2.1 tiny, 2026-12-01 실측, research R3). D-Fire 전체 11,865박스는 약 20분으로 로컬에서 한다.

**Constraints**: 같은 설정(seed 포함)이면 같은 샘플 목록, 외부 데이터셋·가중치 저장소 업로드 금지, 비밀값 코드·문서·로그 금지, 기존 TMS 수집·Bronze·Silver 불변, 학습/검증은 카메라 또는 영상 단위 분리.

**Scale/Scope**: D-Fire 연기 이미지 10,525장(연기 박스 11,865개), 시험 샘플 100장, IJmond 원본 900장·크롭 2,074장(연기 포함 1,109장), 모델 YOLO11n 계열.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판정 | 근거 |
|---|---|---|
| I. 수집 연속성 | ✅ | 수집 Lambda·스케줄·원본 버킷·`tms_cleansys/`를 건드리지 않는다. 변경은 새 폴더 `smoke-video-analysis/`와 이 spec 폴더, `.specify/feature.json`(spec 작업 상태 표시)뿐이다. (FR-011) |
| II. 비밀값 비공개 | ✅ | AWS 키·계정 자격 증명을 쓰지 않는다. 데이터셋 경로는 인자로 받고, 모델 가중치·데이터를 저장소에 올리지 않는다. (FR-009, FR-012) |
| III. 코드로 만들고 적용은 사람이 | ✅ | 이 plan은 AWS 리소스를 만들지 않는다. SageMaker 이전(P4)은 설계만 하고, 리소스 생성은 별도 plan에서 Terraform으로 하며 `apply`는 사람이 한다. |
| IV. 데이터 계약 우선 | ✅ | 기존 Bronze→Silver 계약을 건드리지 않는다. 이 기능의 산출물(샘플 목록, 마스크 지표, 검수 기록, 실험 기록)은 [contracts/experiment-artifacts.md](contracts/experiment-artifacts.md)에 먼저 정의한다. TMS 계약(C 영역)과 연결되는 부분은 없다. |
| V. 같은 조건의 정직한 비교 | ✅ | 학습 방식(순차/혼합/단독)과 모델 크기 비교는 같은 데이터 분할·평가 지표·기준선으로 하고 조건을 실험 기록에 남긴다. (FR-006, FR-007) |
| VI. 설명 가능한 결과 | ✅ | 모든 결과에 데이터셋·모델 버전·seed를 기록한다. 판단 메모는 사전에 정한 기준 표와 함께 남긴다. (FR-005, FR-008) |

### 권한·비용 영향

- 부여하는 AWS 권한: **없음**(이 plan 범위).
- 예상 비용 영향: **AWS 비용 없음**. 로컬 실행이고 SageMaker 이전(P4)은 별도 plan에서 비용을 적는다. 참고용 추정(기획서)은 `ml.g4dn.xlarge` 시간당 약 $0.74, 학습 1회 수 달러 수준이지만 서울 리전 실제 단가로 확인이 필요하다.
- 외부 패키지: `torch`, SAM 2, `ultralytics`는 모델 실행에 필요한 핵심 의존성이다(Complexity Tracking). 수집 Lambda에는 추가하지 않는다.

## 설계 결정 (Phase 0 결과, 근거는 [research.md](research.md))

| # | 결정 | 이유 |
|---|---|---|
| D1 | 시험 샘플은 **연기 박스가 있는 이미지**에서 박스 면적비 **작음(<1%)/중간(1~10%)/큼(≥10%) = 35/35/30**장, 구간마다 불꽃 동반·박스 2개 이상 이미지를 먼저 확보하고 나머지를 무작위로 채운다 | 무작위로 뽑으면 큰 연기(후보의 약 61%)가 대부분이라 작은 연기에서의 실패가 가려진다. 어려운 경우를 먼저 확보하는 순서가 핵심이다. |
| D2 | 구간은 **이미지 안에서 가장 큰 연기 박스**의 면적비로 정한다(이미지 단위) | 이미지 단위로 한 번만 뽑는 단순화. 박스 단위 평가는 마스크 생성 이후 박스별 지표로 한다. |
| D3 | 마스크는 **연기 박스 1개당 1개**, 박스 좌표(YOLO 정규화 → 픽셀)를 SAM 2에 입력한다. 모델은 가장 작은 크기부터 시험한다 | 박스 단위로 품질을 평가·필터링해야 한다. 크기 비교는 시험 결과를 본 뒤. |
| D4 | 마스크 품질은 **지표 + 사람 검수**로 판단한다. 지표: 박스 대비 마스크 면적비, 생성 신뢰도, 마스크 조각 수. 검수: 쓸 만함/애매함/실패 3단계, 박스 크기 구간별 집계 | 연기는 경계가 흐려 자동 지표만으로는 배경 혼입·옅은 연기 누락을 놓친다. 지표는 대량 생성 때 자동 필터 기준을 정하는 데도 쓴다. |
| D5 | IJmond 일치도는 **정답 마스크에서 추출한 박스**로 SAM 2 마스크를 만들어 비교한다. 정답은 고불투명(255)+저불투명(155)을 합친 이진 마스크, 카메라(`kooks_1`, `kooks_2`, `hoogovens_6_7`)별로 집계한다 | IJmond의 제공 분할(`split_by_camera`)과 맞추고 kooks_2 편중(원본 85%)을 보정한다. |
| D6 | **IJmond 일치도는 단독으로 결론짓지 않는다.** 정답 마스크가 SAM으로 초기 생성된 것이라 편향이 있고, 일부 연기는 미라벨이다. 낮은 일치도 샘플은 원인(라벨 누락/경계 모호/생성 실패)을 눈으로 분류한다 | 일치도가 높아도 육안으로 나쁘면 편향을 의심한다(판단 기준 표). |
| D7 | **흰 수증기는 연기가 아니며 배경으로 둔다(정의 B)**(spec Clarifications 2026-11-30 Q2, 2026-11-23의 "흰 수증기 포함" 결정을 대체). IJmond의 미라벨 수증기는 이 정의와 일치하므로 보충 라벨링하지 않는다. 대신 **수증기 오경보 평가**(spec FR-013)를 채택 조건에 넣는다. smoke / steam 2클래스는 보류(spec Q4, 재검토 조건 포함) | IJmond 라벨이 이미 정의 B와 같아 데이터를 그대로 쓸 수 있다. D05는 수증기에 반응하지 않았다(Pixabay 수증기 영상 최고 점수 0.011). 2클래스는 수증기 약 700장·박스 2천 개 안팎의 전체 라벨링이 필요해 지금의 결과물에 비해 비용이 크다. |
| D8 | **판단 기준은 결과를 보기 전에 문서화**한다. 기준 표는 기획서 §4.2.2(D-Fire 육안 쓸 만함 약 70%/50%, IJmond 일치도와 육안의 방향, 라벨 누락, 학습 방식 비교)를 쓰고, 숫자는 첫 결과 후 한 번만 조정한다 | 결과를 본 뒤 기준을 바꾸면 "이 정도면 괜찮다"로 흐른다. |
| D9 | Detection은 D-Fire의 **클래스 0(smoke)만** 쓴다(클래스 1 fire 제외). D-Fire에는 검증 분할이 없어 train에서 따로 나눈다 **불꽃만 있어 연기 박스가 없는 이미지(1,164장)는 학습에서 제외**하고, 연기·불꽃이 모두 없는 이미지(9,838장)는 빈 라벨로 유지한다(2026-11-23 우선 결정, 포함은 비교 실험으로 후속 검토). | 클래스 번호는 공식 분포와 직접 대조해 확인했다(0 = smoke). 영상 단위 분할 가능 여부는 research.md R4. |
| D10 | D-Fire 점수는 **참고값**이다. 굴뚝 도메인 성능으로 해석하지 않는다 | D-Fire는 화재·산불 연기 중심이고, 같은 영상의 인접 프레임이 train/test에 섞였을 수 있다(영상 식별 정보 없음). |
| D11 | Segmentation 학습은 **순차**(D-Fire SAM 2 마스크 사전 학습 → IJmond 파인튜닝)를 기본안으로 하고, **혼합**과 **IJmond 단독**을 같은 분할·지표·기준선으로 비교한다 | 어느 방식이 나은지는 실험으로 정한다(spec US3). |
| D12 | **로컬에서 먼저 검증하고 SageMaker로 이전**한다(spec Q3). 스크립트는 입출력 경로를 인자로 받아 로컬 경로와 S3 경로로 모두 쓸 수 있게 한다 | 환경 설정과 품질 문제를 섞지 않고, 이전 비용을 줄인다. |
| D13 | 외부 데이터셋(D-Fire, IJmond)과 학습 결과물(가중치 등)은 저장소에 올리지 않는다. 폴더 `smoke-video-analysis/.gitignore`가 `data/`, `weights/`, `runs/`를 제외한다 | 저장소가 public이고 용량·라이선스 문제가 있다. |

## Project Structure

### Documentation (this feature)

```text
specs/b-collection/104-smoke-video-sam2/
├── spec.md
├── plan.md                              # 이 파일
├── research.md                          # Phase 0: 결정과 미확인 사항
├── data-model.md                        # Phase 1: 산출물 항목(필드)
├── quickstart.md                        # Phase 1: 단계별 검증 방법
├── contracts/
│   └── experiment-artifacts.md          # Phase 1: 산출물 파일의 이름·열·저장 규칙
├── checklists/requirements.md
└── tasks.md                             # Phase 2 (/speckit-tasks, 이 명령에서는 만들지 않음)
```

### Source Code (repository root)

```text
smoke-video-analysis/
├── .gitignore                           # data/, weights/, runs/, overlay_out/ 제외 (있음)
├── README.md                            # (있음)
├── docs/
│   ├── 연기_Detection_Segmentation_기획서.md   # (있음) 배경·결정 이력
│   └── 작업순서_SAM2_시험.md                  # (있음) 단계별 작업과 이유
├── scripts/
│   ├── overlay_ijmond.py                # (있음) IJmond 마스크 겹쳐 보기
│   ├── sample_dfire.py                  # 예정: P2 D-Fire 샘플 추출
│   ├── gen_masks_sam2.py                # 예정: P2 박스 → SAM 2 마스크 + masks_info.csv
│   ├── overlay_dfire_masks.py           # 예정: P2 D-Fire 마스크 겹쳐 보기(검수)
│   ├── eval_sam2_ijmond.py              # 예정: P2 IJmond 정답 대비 일치도
│   ├── prepare_yolo_dataset.py          # 예정: P1·P3 학습용 데이터 구성(분할 포함)
│   └── train_*.py                       # 예정: P1·P3 학습·평가
├── src/                                 # 예정: 공용 순수 함수(좌표 변환, 구간 판정, 일치도)
├── tests/                               # 예정: 단위 테스트
└── data/                                # 저장소 제외: dfire/, ijmond_seg/, dfire_sam_sample/, sam2_out/
```

**Structure Decision**: 팀 규칙("폴더 이름은 하는 일 기준")에 따라 저장소 루트에 `smoke-video-analysis/`를 둔다. 기존 `k_tms_synthetic/`과 같은 최상위 폴더 방식이다. 새 폴더이므로 담당자가 `.github/CODEOWNERS`에 한 줄을 추가해야 한다(그 파일은 A 소관이라 리뷰 필요).

## 구현 단계

| 단계 | 내용 | 완료 조건 | 관련 스토리 |
|---|---|---|---|
| P1-1 | D-Fire 연기 단일 클래스 데이터 구성(검증 분할 포함) | 분할 방식 기록 | US1 |
| P1-2 | YOLO11n Detection 학습·평가 | 지표 + 학습 조건 기록, D-Fire 점수는 참고값 명시 | US1 |
| P2-1 | `sample_dfire.py`: 연기 박스 이미지 후보 추림, 구간별 샘플링, 샘플 목록 CSV | 같은 seed로 같은 100장, 구간 35/35/30 | US2 |
| P2-2 | `gen_masks_sam2.py`: 박스 좌표 변환, SAM 2 프롬프트, 박스별 PNG, `masks_info.csv` | 100장의 모든 연기 박스에 마스크 + 지표 | US2 |
| P2-3 | 겹쳐 보기 + 검수 기록(`review.csv`) | 박스별 평가와 구간별 비율 | US2 |
| P2-4 | `eval_sam2_ijmond.py`: 정답 박스로 SAM 2 마스크 생성 후 IoU, 카메라별 집계, 낮은 샘플 원인 분류 | 통계 표 + 원인 메모 | US2 |
| P2-5 | 판단 메모(기준 표 대입, 진행/변경) | 메모 문서 | US2 |
| P3-0 | **IJmond 라벨 없는 연기 정량화와 처리 방침 결정(T046·T047), 수증기 오경보 평가(T047a)** (파인튜닝 결과 해석 전, 정의 B) | 방침 문서 | US3 |
| P3-1 | D-Fire(SAM 2 마스크, 필터링 후) 사전 학습 | 학습 기록 | US3 |
| P3-2 | IJmond 파인튜닝, 순차/혼합/단독 비교표 | 같은 분할·지표·기준선 | US3 |
| P4 | SageMaker Training Job 이전 설계(스크립트 입출력 추상화, 데이터·결과의 S3 경로 규칙) | 설계 문서(별도 plan에서 리소스·비용) | US3 |

P2(SAM 2 시험)가 통과하지 않으면 P3의 D-Fire 마스크 사전 학습 비중을 줄이고 자체 굴뚝 영상 비중을 늘리는 쪽으로 계획을 바꾼다(기획서 §4.2.2). P1(Detection)은 P2 결과와 독립이며 먼저 진행한다.

## Complexity Tracking

> Constitution Check에는 위반이 없다. 아래는 plan 운영 제약(외부 패키지는 이유를 적는다)에 따른 기록이다.

| 항목 | 왜 필요한가 | 더 단순한 대안을 쓰지 않은 이유 |
|---|---|---|
| `torch` + SAM 2 공식 패키지 | 박스 → 마스크 변환이 이 기능의 핵심 가정이다 | 마스크를 사람이 직접 그리면 D-Fire 1만 장 규모에 비현실적 |
| `ultralytics` (YOLO11) | Detection·Segmentation 학습과 평가를 하나의 도구로 한다 | 직접 구현은 범위를 벗어난다. **라이선스는 AGPL-3.0이며, 저장소가 public이라 research.md R5의 확인이 필요하다** |
| 새 최상위 폴더 `smoke-video-analysis/` | 기존 TMS 폴더(`services/`, `k_tms_synthetic*`)와 의존성·성격이 다르다 | 기존 폴더에 섞으면 TMS 파이프라인과 의존성이 엉킨다 |

## 위험과 대응

| 위험 | 대응 |
|---|---|
| SAM 2 마스크가 연기의 흐린 경계에서 품질이 낮다 | P2 시험과 판단 기준으로 대량 작업 전에 확인. 낮으면 D-Fire 마스크 비중 축소 |
| IJmond 정답 마스크의 SAM 편향, 미라벨(흰 수증기) | 일치도 단독 결론 금지(D6), 파인튜닝 전 방침 결정(D7) |
| 학습 카메라가 `kooks_2` 1대에 편중 | 제공 분할 외에 시간순 분할도 확인, 최종 일반화는 자체 굴뚝 영상으로 판단(후속 spec) |
| D-Fire 분할에 영상 누수 | D-Fire 점수는 참고값(D10), 가능하면 파일명 단위 블록 분할(R4) |
| 로컬 GPU 없음 | 시험은 CPU로 시도, 느리면 외부 GPU 환경 검토, 학습은 SageMaker |
| 팀이 영상 분석을 프로젝트 범위로 인정하지 않을 수 있다 | PR 리뷰에서 확인(spec Q1). 합의가 없으면 이 spec의 위치를 다시 정한다 |
| Ultralytics AGPL-3.0과 public 저장소 | research.md R5. 이전의 "내부용이라 영향 낮음" 판단은 저장소가 public이라는 사실을 반영하지 않았다 |
