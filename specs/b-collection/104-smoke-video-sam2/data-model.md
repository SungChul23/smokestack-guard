# Data Model: 굴뚝 연기 영상 분석 — SAM 2 시험과 학습 (104)

이 기능은 데이터베이스를 쓰지 않는다. 아래는 **산출물 파일의 항목(필드)**이다. 파일 이름·열 이름·저장 규칙은 [contracts/experiment-artifacts.md](contracts/experiment-artifacts.md)에 있다.

## 엔터티

### 시험 샘플 (SampleItem) — `sample_list.csv`
D-Fire에서 뽑은 이미지 한 장.

| 필드 | 의미 |
|---|---|
| file | 샘플 파일명(`<split>__<원본명>.jpg`) |
| split | 원본 분할(`train`/`test`) |
| n_smoke_boxes | 이미지의 연기 박스 수 |
| max_box_area_ratio | 가장 큰 연기 박스의 이미지 대비 면적비 |
| bin | 크기 구간(`small`/`medium`/`large`) |
| has_fire | 불꽃 박스 동반 여부(0/1) |

- 규칙: 연기 박스(클래스 0)가 1개 이상인 이미지만. 구간 경계는 0.01, 0.10. 같은 seed·설정이면 같은 목록.

### 마스크 결과 (MaskRecord) — `masks_info.csv` + 박스별 PNG
연기 박스 하나에 대해 만든 마스크.

| 필드 | 의미 |
|---|---|
| file | 소속 이미지 파일명 |
| box_idx | 이미지 안 박스 번호(0부터) |
| mask_file | 마스크 PNG 파일명(`<이미지명>_box<번호>.png`, 값 0/255) |
| box_area_ratio | 박스의 이미지 대비 면적비 |
| mask_area_ratio | 마스크의 이미지 대비 면적비 |
| mask_to_box_ratio | 마스크 면적 / 박스 면적 |
| score | 마스크 생성 신뢰도 |
| n_components | 마스크의 연결 조각 수 |
| model | 사용한 모델 이름·크기 |
| elapsed_s | 처리 시간(초) |

- 규칙: `mask_to_box_ratio`와 `n_components`는 대량 생성 때 자동 필터 기준을 정하는 재료다(기준값은 시험 결과로 확정).

### 검수 기록 (ReviewRecord) — `review.csv`
사람이 마스크 하나에 내린 평가.

| 필드 | 의미 |
|---|---|
| file, box_idx | 대상 마스크 |
| verdict | `ok`(쓸 만함) / `maybe`(애매함) / `fail`(실패) |
| fail_type | 실패 유형(경계 부정확, 배경 혼입, 옅은 연기 누락, 과대 마스크, 기타) |
| steam | 흰 수증기 처리: `included`/`missed`/`n/a` |
| bin | 박스 크기 구간 |
| note | 자유 메모 |

- 규칙: 흰 수증기는 연기가 아니다(정의 B, spec Clarifications 2026-11-30 Q2). 마스크가 수증기까지 연기로 덮으면 `steam = included`로 기록한다. 구간별 `ok` 비율을 집계한다.

### 일치도 측정 (AgreementRecord) — `iou_ijmond.csv`
IJmond 정답 마스크와 SAM 2 마스크의 비교.

| 필드 | 의미 |
|---|---|
| file | IJmond 크롭 파일명 |
| camera | `kooks_1`/`kooks_2`/`hoogovens_6_7` |
| iou | 정답(255+155 합친 이진)과의 IoU |
| low_opacity_share | 정답 마스크 중 저불투명 비율 |
| box_source | 박스 추출 방식(마스크 전체의 외접 박스 / 연결 성분별 박스) |
| cause | 낮은 IoU의 원인: `label_missing`/`ambiguous_edge`/`sam_fail`/`n/a` |

- 규칙: 원본과 크롭을 같은 분할에 배정한다. 일치도는 단독 결론에 쓰지 않는다(plan D6).

### 판단 메모 (DecisionMemo) — `decision-memo.md`
사전 기준 표에 결과를 대입한 결론.

| 필드 | 의미 |
|---|---|
| criteria | 기준 항목별 기준값(결과 확인 전에 작성) |
| results | 항목별 결과 |
| decision | `go`(진행) / `change`(계획 변경) |
| changes | 변경 내용(`change`일 때) |
| date | 작성일 |

- 규칙: 기준 표는 결과를 보기 전에 문서화한다. 첫 결과 후 한 번만 조정하며 조정 사실을 남긴다.

### 학습 실험 (ExperimentRecord) — `experiments.csv`
한 번의 학습·평가.

| 필드 | 의미 |
|---|---|
| exp_id | 실험 번호 |
| task | `detect`/`segment` |
| data | 학습 데이터 구성(예: `dfire`, `dfire_sam2→ijmond`, `dfire+ijmond`, `ijmond`) |
| split_rule | 학습/검증 분할 방식(카메라/영상 단위 등) |
| model | 모델 이름·크기 |
| seed | 난수 seed |
| metrics | 평가 지표(Detection: mAP@0.5, mAP@0.5:0.95, P/R / Segmentation: mask IoU, mask mAP) |
| env | 실행 환경(로컬/SageMaker, GPU) |
| note | D-Fire 점수 참고값 여부 등 |

- 규칙: 학습 방식 비교는 같은 `split_rule`·지표·기준선으로 한다(FR-007).

## 관계

```
SampleItem 1 ── n MaskRecord 1 ── 1 ReviewRecord
IJmond 이미지 1 ── 1 AgreementRecord
ReviewRecord + AgreementRecord → DecisionMemo
ExperimentRecord(detect) — DecisionMemo와 독립
ExperimentRecord(segment) ← (DecisionMemo 결과가 진행일 때)
```

## 상태 흐름

```
샘플 추출 → 마스크 생성 → 검수 → 일치도 → 판단 메모 → (go) → 학습 실험
                                                     ↘ (change) → 계획 수정 후 재시험
```
