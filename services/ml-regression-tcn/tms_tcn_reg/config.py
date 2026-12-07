"""Issue #111 TCN 회귀 계약."""
from .common.config import CEMS_INPUT_URI, FEATURE_COLUMNS, REGION

MODEL_BUCKET = "sagemaker-ap-northeast-2-952900391026"
OUTPUT_URI = f"s3://{MODEL_BUCKET}/e-ml-training-6/TCN"
MODELS = {
    "N6.5-R": ("nox", "ktms", "direct"),
    "N6.6-R": ("nox", "ktms", "delta"),
    "S6.5-R": ("sox", "tw_cems", "direct"),
    "S6.6-R": ("sox", "tw_cems", "delta"),
}
SEQUENCE_COLUMNS = tuple(f"ratio_lag_{minutes}m" for minutes in (150, 120, 90, 60, 30)) + ("ratio_pct",)
ARCHITECTURE = dict(sequence_length=6, auxiliary_features=22, hidden_channels=32,
                    kernel_size=3, dilations=(1, 2), dropout=0.1)
TRAINING = dict(batch_size=2048, max_epochs=20, patience=4, seed=42, cpu_threads=4,
                learning_rate=0.001, weight_decay=0.0001, loss="MSELoss", optimizer="AdamW")
SURGE_DELTA_PP = 20.0

