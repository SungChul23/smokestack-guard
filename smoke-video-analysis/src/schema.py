# 시험 샘플 목록의 열
SAMPLE_LIST = ["file", "split", "n_smoke_boxes", "max_box_area_ratio", "bin", "has_fire"]

# SAM 2 마스크 품질 지표 열
MASKS_INFO = ["file", "box_idx", "mask_file", "box_area_ratio", "mask_area_ratio",
                        "mask_to_box_ratio", "score", "n_components", "model", "elapsed_s"]

# 사람이 마스크를 검수한 기록의 열
REVIEW = ["file", "box_idx", "verdict", "fail_type", "steam", "bin", "note"]

# ijmond 정답 마스크와의 일치도 열
IOU_IJMOND = ["file", "camera", "iou", "low_opacity_share", "box_source", "cause"]

# 학습 실험 기록 열
EXPERIMENTS = ["exp_id", "task", "data", "split_rule", "model", "seed", "metrics", "env", "note"]

# 이름 -> 열 목록 사건
CSV_COLUMNS = {
    "sample_list": SAMPLE_LIST,
    "masks_info": MASKS_INFO,
    "review": REVIEW,
    "iou_ijmond": IOU_IJMOND,
    "experiments": EXPERIMENTS
}