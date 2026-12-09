# smoke-video-analysis

동영상에서 YOLO 기반으로 굴뚝 연기를 Detection·Segmentation하고, 발생 시점·지속 시간·면적 변화를 시계열로 분석하는 프로젝트.

- 기획서: [docs/연기_Detection_Segmentation_기획서.md](docs/연기_Detection_Segmentation_기획서.md)
- 데이터셋(D-Fire, IJmond)은 `data/` 아래에 둔다(`data/dfire`, `data/ijmond_seg`). `data/`는 `.gitignore`로 제외되어 git에 올라가지 않는다. 스크립트는 경로를 인자로 받는다.

## 구조
```
docs/       기획서
scripts/    유틸 스크립트 (overlay_ijmond.py: IJmond 마스크 겹쳐 보기)
notebooks/  Colab 시험용 노트북
src/        분석·실시간 작업자 코드 (live_config, live_worker, uploader, broadcaster 등)
tests/      pytest
config/     실시간 작업자 설정 예시 (실제 설정은 커밋하지 않음)
```

## 현재 단계
1. D-Fire 확보·샘플링
2. SAM 2 마스크 시험(샘플) → 품질 검증(IJmond 기준)
3. 결과에 따라 D-Fire 전체 마스크 생성 및 학습 단계로 진행
