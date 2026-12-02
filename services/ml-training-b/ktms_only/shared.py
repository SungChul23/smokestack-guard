"""기존 B의 순수 계약·평가·계측을 별도 모듈 이름으로 재사용. 조회·학습 없음."""
import importlib
import sys
import types
from pathlib import Path

namespace = "_v4_legacy_b"
if namespace not in sys.modules:
    package = types.ModuleType(namespace)
    package.__path__ = [str(Path(__file__).resolve().parents[1])]
    sys.modules[namespace] = package
def __getattr__(name):
    modules = {
        "legacy_config": "config",
        "legacy_contract": "contract",
        "legacy_evaluation": "evaluation",
        "legacy_dataset": "dataset",
        "monitoring": "monitoring",
        "submission": "sagemaker_job",
    }
    if name not in modules:
        raise AttributeError(name)
    return importlib.import_module(f"{namespace}.{modules[name]}")
