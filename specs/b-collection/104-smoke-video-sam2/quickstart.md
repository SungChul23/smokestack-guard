# Quickstart: 104 검증 가이드

기능이 끝까지 동작하는지 **단계별로 확인**하는 방법이다. 구현 코드는 담지 않는다. 구현은 `tasks.md`와 구현 단계에서 한다.

## 사전 준비

- 작업 폴더: 저장소 루트의 `smoke-video-analysis/`
- 데이터: `smoke-video-analysis/data/dfire`, `data/ijmond_seg`(저장소에는 없음. 각자 내려받는다)
  - D-Fire: <https://github.com/gaiasd/DFireDataset>의 안내에 따라 다운로드
  - IJmond: arXiv 2603.23754의 DOI(figshare)에서 다운로드
- 확인: `data/dfire/train/images`에 17,221장, `data/dfire/test/images`에 4,306장, `data/ijmond_seg/test/images`에 900장, `data/ijmond_seg/test/cropped/images`에 2,074장
- Python 3.11 이상. 로컬 GPU 유무는 `nvidia-smi`로 확인한다(없어도 P1은 시도 가능, 느릴 수 있음).

## 검증 시나리오 1 — Detection 베이스라인 (US1, SC-001)

1. D-Fire 연기(클래스 0)만 쓰도록 구성하고 검증 분할을 만든다(분할 방식 기록).
2. 학습·평가를 실행한다.
3. **기대**: `experiments.csv`에 지표와 학습 조건이 기록되고, 같은 조건으로 다시 학습했을 때 비교할 수 있다.
4. **기대**: 결과에 "D-Fire 점수는 참고값이며 굴뚝 도메인 성능이 아니다"가 명시되어 있다.

## 검증 시나리오 2 — 샘플 추출의 재현성 (US2, SC-002)

1. 같은 seed로 `sample_dfire.py`를 두 번 실행한다.
2. **기대**: 두 번의 `sample_list.csv`의 `file` 열이 같다.
3. **기대**: `bin`별 개수가 small 35 / medium 35 / large 30이다. 합계 100.
4. **기대**: 모든 행에서 `n_smoke_boxes >= 1`이다(연기 박스가 없는 이미지가 섞이지 않았다).
5. **기대**: 불꽃 동반(`has_fire = 1`)과 박스 2개 이상 이미지가 구간마다 포함되어 있다.

## 검증 시나리오 3 — 마스크 생성의 완전성 (US2, SC-003)

1. 샘플 100장에 `gen_masks_sam2.py`를 실행한다.
2. **기대**: 샘플의 모든 연기 박스에 대응하는 마스크 PNG가 있고, `masks_info.csv`의 행 수가 샘플의 연기 박스 수와 같다.
3. **기대**: 모든 행에 `mask_area_ratio`, `score`, `n_components`가 채워져 있다(빈 값 없음).
4. **기대**: 마스크 PNG는 값 0/255의 단일 채널이고 원본 이미지와 같은 크기다.

## 검증 시나리오 4 — 검수와 집계 (US2, SC-004)

1. 겹쳐 보기 시트를 만들어 박스마다 `verdict`를 기록한다(흰 수증기는 연기로 보지 않고, 마스크가 수증기를 포함했는지 `steam`에 기록한다).
2. **기대**: `review.csv`의 행 수가 `masks_info.csv`와 같다.
3. **기대**: 박스 크기 구간별 `ok` 비율이 계산된다(예: small 몇 %, medium 몇 %, large 몇 %).

## 검증 시나리오 5 — IJmond 일치도 (US2, SC-005)

1. IJmond 크롭(연기 포함, 카메라가 섞이도록)에서 정답 마스크로 박스를 만들어 SAM 2 마스크를 생성하고 `iou_ijmond.csv`를 만든다.
2. **기대**: 카메라별 평균·중앙값 IoU가 산출된다.
3. **기대**: IoU가 낮은 샘플에 `cause`가 분류되어 있다.
4. **주의**: IJmond 정답은 SAM 기반이라 일치도가 높게 나올 수 있다. 일치도만으로 결론짓지 않는다.

## 검증 시나리오 6 — 판단 메모 (US2, SC-006)

1. `results/decision-memo.md`에 기준 표를 **결과를 보기 전에** 작성한다.
2. 시나리오 4·5의 결과를 기준 표에 대입한다.
3. **기대**: 다른 팀원이 기준과 결과만 보고 같은 결정(진행/변경)에 도달할 수 있다.

## 검증 시나리오 7 — Segmentation 학습 방식 비교 (US3, SC-007)

1. P3-0(IJmond 미라벨 처리 방침)이 끝났는지 확인한다.
2. 순차/혼합/IJmond 단독을 같은 분할(카메라 단위)·같은 지표·같은 기준선으로 학습한다.
3. **기대**: 비교표가 `experiments.csv`로 남고, 어느 방식이 나은지 근거와 함께 판단할 수 있다.

## 저장소 점검 (SC-008)

- `git status`에서 `data/`, `weights/`, `runs/` 아래 파일이 보이지 않아야 한다.
- 커밋할 CSV에 비밀값이 없고 이미지·마스크 파일이 포함되지 않았다.
