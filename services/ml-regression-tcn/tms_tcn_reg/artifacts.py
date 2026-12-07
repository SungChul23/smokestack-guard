"""모델 가중치 및 JSON을 하나의 새 디렉터리로 저장한다."""
import json
import os
import sys
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import torch


def _json_value(value):
    """지원 기본 타입만 변환하며 결측·비유한 수치·알 수 없는 타입은 거부한다."""
    if value is pd.NaT or value is pd.NA:
        raise ValueError("JSON에 NaT 또는 pd.NA를 저장할 수 없습니다")
    if isinstance(value, np.datetime64):
        if np.isnat(value):
            raise ValueError("JSON에 NaT를 저장할 수 없습니다")
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        converted = value.item()
        if isinstance(converted, np.generic):
            raise TypeError(f"정밀도 보존 변환을 지원하지 않는 NumPy 타입: {type(value).__name__}")
        return _json_value(converted)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("JSON에 NaN 또는 Infinity를 저장할 수 없습니다")
        return value
    # ISO 8601 표현으로 날짜·시간의 정밀도와 시간대 오프셋을 보존한다.
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("JSON 객체의 키는 문자열이어야 합니다")
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    raise TypeError(f"JSON 저장을 지원하지 않는 타입: {type(value).__name__}")


def _publish_directory(source: Path, destination: Path) -> None:
    """동일 파일시스템에서 기존 경로를 대체하지 않는 원자적 이동을 수행한다."""
    if os.name == "nt":
        # Windows rename은 목적지가 이미 존재하면 실패한다.
        source.rename(destination)
    elif sys.platform == "linux":
        # 일반 POSIX rename은 빈 디렉터리를 덮어쓸 수 있어 NOREPLACE를 사용한다.
        import ctypes
        import errno

        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise OSError(errno.ENOTSUP, "원자적 비덮어쓰기 renameat2를 지원하지 않습니다")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(destination))
    else:
        raise NotImplementedError("원자적 비덮어쓰기 저장은 Windows와 Linux에서 지원합니다")



def save(model, metadata, metrics, directory):
    contents = {"metadata.json": metadata, "metrics.json": metrics}
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".tcn-", dir=directory.parent) as temporary:
        staging = Path(temporary) / "result"
        staging.mkdir()
        torch.save(model.state_dict(), staging / "model.pt")
        for name, payload in contents.items():
            content = json.dumps(_json_value(payload), ensure_ascii=False, indent=2, allow_nan=False)
            (staging / name).write_text(content + "\n", encoding="utf-8")
        _publish_directory(staging, directory)
    return directory