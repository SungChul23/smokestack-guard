"""기존 B의 절대 import 모듈을 이름 충돌 없이 로딩한다."""
from functools import cache
from importlib import import_module
from pathlib import Path
import sys

B_ROOT = Path(__file__).resolve().parents[1] / "ml-training-b"
LEGACY_NAMES = {"artifacts", "config", "contract", "dataset", "evaluation", "shared",
                "monitoring", "sagemaker_job", "v2"}


def _legacy_name(name):
    return name.partition(".")[0] in LEGACY_NAMES


@cache
def load(name, *, domestic=False):
    # 각 기존 모듈은 로딩 시 자기 폴더의 config 등을 참조한다.
    saved = {key: value for key, value in sys.modules.copy().items() if _legacy_name(key)}
    for key in saved:
        del sys.modules[key]
    sys.path.insert(0, str(B_ROOT / "ktms_only" if domestic else B_ROOT))
    try:
        return import_module(name)
    finally:
        sys.path.pop(0)
        for key in tuple(sys.modules):
            if _legacy_name(key):
                del sys.modules[key]
        sys.modules.update(saved)

