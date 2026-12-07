"""Issue #115 대만 CO 학습 진입점."""
import argparse
import os

from tms_co.config import MODELS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--input", default=os.environ.get("SM_CHANNEL_TRAIN"))
    parser.add_argument("--input-uri")
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    args = parser.parse_args()
    if not args.input or not args.output_dir:
        parser.error("대만 CO train 채널과 모델 출력 위치가 필요합니다")
    if args.model_id == "C6-C":
        from tms_co.classifier import run
    else:
        from tms_co.regressor import run
    return run(args.model_id, args.output_dir, args.input, args.input_uri)


if __name__ == "__main__":
    main()

