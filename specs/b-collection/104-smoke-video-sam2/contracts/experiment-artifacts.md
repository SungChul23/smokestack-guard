# Contract: 실험 산출물 파일 (104)

이 기능은 외부에 노출하는 API가 없다. 대신 **팀원이 같은 형식으로 결과를 주고받을 수 있도록** 산출물 파일의 위치·이름·열을 정의한다. 필드 의미는 [data-model.md](../data-model.md)에 있다.

## 1. 저장 위치와 커밋 규칙

저장소가 **public**이다. 아래 구분을 지킨다(spec FR-009).

| 종류 | 위치 | 저장소 커밋 |
|---|---|---|
| 외부 데이터셋 원본(D-Fire, IJmond) | `smoke-video-analysis/data/dfire`, `data/ijmond_seg` | ❌ 금지(`.gitignore`가 `data/` 제외) |
| 시험 샘플 이미지·라벨 복사본 | `smoke-video-analysis/data/dfire_sam_sample/` | ❌ |
| SAM 2 마스크 PNG, 겹침 이미지 | `smoke-video-analysis/data/sam2_out/` | ❌ |
| 모델 가중치, 학습 로그(`runs/`) | `smoke-video-analysis/weights/`, `runs/` | ❌ |
| **샘플 목록·지표·검수·일치도 CSV(요약)** | `specs/b-collection/104-smoke-video-sam2/results/` | ✅ (파일 목록·수치만, 이미지 포함 금지) |
| 판단 메모 | `specs/b-collection/104-smoke-video-sam2/results/decision-memo.md` | ✅ |

- CSV에 외부 데이터의 이미지 파일명이 들어가는 것은 허용하지만, 이미지·마스크 파일 자체는 커밋하지 않는다.
- 비밀값(키, 계정 정보)은 어떤 파일에도 쓰지 않는다(FR-012).

## 2. 파일 이름 규칙

- 샘플 파일: `<split>__<원본 파일 stem>.jpg` / `.txt` (예: `train__AoF04352.jpg`). train·test의 이름 충돌을 막는다.
- 마스크 파일: `<샘플 stem>_box<번호>.png` (예: `train__AoF04352_box0.png`). 값은 0/255의 단일 채널.
- 결과 CSV는 UTF-8(BOM 포함 허용)이고 첫 줄은 헤더다.

## 3. CSV 열 (고정)

### `sample_list.csv`
`file, split, n_smoke_boxes, max_box_area_ratio, bin, has_fire`

### `masks_info.csv`
`file, box_idx, mask_file, box_area_ratio, mask_area_ratio, mask_to_box_ratio, score, n_components, model, elapsed_s`

### `review.csv`
`file, box_idx, verdict, fail_type, steam, bin, note`
- `verdict`: `ok` / `maybe` / `fail`
- `steam`: `included` / `missed` / `n/a`

### `iou_ijmond.csv`
`file, camera, iou, low_opacity_share, box_source, cause`
- `cause`: `label_missing` / `ambiguous_edge` / `sam_fail` / `n/a`

### `experiments.csv`
`exp_id, task, data, split_rule, model, seed, metrics, env, note`

열을 추가·삭제·이름 변경할 때는 이 계약 문서를 먼저 고치고 PR에 알린다.

## 4. 재현성 규칙

- 샘플 추출은 seed를 인자로 받고, 기본 seed와 사용한 seed를 실행 로그에 남긴다.
- 같은 데이터·같은 seed·같은 설정이면 `sample_list.csv`가 같아야 한다(SC-002).
- 모든 지표 파일에는 `model`(또는 모델 정보 열)과 사용한 데이터셋 이름이 포함되어야 한다(FR-008).

## 5. 사전 기준(판단 메모)

- 판단 기준 표는 `decision-memo.md`의 **"기준(결과 확인 전)"** 절에 먼저 쓰고, 결과를 본 뒤에 같은 문서의 "결과"와 "결정" 절을 채운다.
- 기준 숫자를 조정했다면 "조정 이력" 절에 날짜·이유를 남긴다. 한 번만 조정한다(FR-005).
