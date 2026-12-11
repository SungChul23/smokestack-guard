'''
- 작업자 설정 파일을 읽어 기본값을 채우고 점검
- 비밀값은 설정에 두지 않음
- 송출 키는 SSM 파라미터 이름으로만 적음
'''
import copy
import os
import re
import tomllib
from pathlib import Path

# 기본값. None = 반드시 적어야 하는 값
DEFAULTS = {
    "worker": None,
    "source": {"name": None, "url": None},
    "model": {"name": "S07", "weights": "runs/ijmond_seg_s07_neg300/weights/best.pt", "task": "seg",
              "conf": 0.15, "imgsz": 640},
    "rules": {"fps": 2, "n_on": 3, "m_off": 4, "thr_on": 0.01, "max_gap": 10},
    "video": {"width": 1280, "height": 720, "fps": 30, "bitrate_kbps": 2500},
    "upload": {"enabled": False, "bucket": "", "prefix": "", "aws_profile": "smoke-worker",
               "heartbeat_seconds": 5, "series_seconds": 1},
    "broadcast": {"enabled": False, "ingest_endpoint": "", "stream_key_param": ""},
    "control": {"poll_seconds": 10, "viewer_fresh_seconds": 90, "linger_seconds": 180,
                "max_broadcast_seconds": 14400},
    "spool": {"dir": "", "max_age_hours": 24},
    "alert": {"enabled": False, "min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0},
}

SECRET_WORDS = {"key", "secret", "token", "password"}
SECRET_VALUES = [re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
                 re.compile(r"\bsk_[A-Za-z0-9_-]{8,}"),
                 re.compile(r"rtmps?://\S+/app/\S+")]

# 경고 기준 범위: (이름, 맞는지 검사, 틀릴 때 이유)
ALERT_RANGES = [
    ("min_duration_s", lambda v: v > 0, "0보다 커야 함"),
    ("min_max_area_pct", lambda v: 0 < v <= 100, "0보다 크고 100 이하여야 함"),
    ("cooldown_min", lambda v: v >= 0, "0 이상이여야 함")
]

class ConfigError(ValueError):
    pass

def _check_secrets(name, value):
    '''
        이름 또는 값이 비밀값처럼 보이면 이유를 돌려줌, 괜찮으면 None
    '''
    leaf = name.split(".")[-1].lower()
    if leaf.endswith("_param"):
        if not (isinstance(value, str) and (value == "" or value.startswith("/"))):
            return f"{name}: SSM 파라미터 이름만 적음"
        return None
    if any(w in leaf for w in SECRET_WORDS):
        return f"{name}: 비밀값으로 보이는 항목은 설정에 두지 않음"
    if isinstance(value, str) and any(p.search(value) for p in SECRET_VALUES):
        return f"{name}: 키처럼 보이는 값"
    return None

def _merge(defaults, data, prefix, errors):
    '''
        기본값 위에 설정을 덮음. 나머지는 errors에 모음
    '''
    out = {}
    for name in data:
        if name not in defaults:
            errors.append(f"{prefix}{name}: 모르는 설정")
    for name, default in defaults.items():
        full = prefix + name
        if isinstance(default, dict):
            sub = data.get(name, {})
            if not isinstance(sub, dict):
                errors.append(f"{full}: [{full}] 표여야 함")
                sub = {}
            out[name] = _merge(default, sub, full + ".", errors)
            continue
        if name not in data:
            out[name] = copy.copy(default)
            continue
        value = data[name]
        reason = _check_secrets(full, value)
        if reason:
            errors.append(reason)
        elif default is not None and not _same_type(default, value):
            errors.append(f"{full}: {type(default).__name__} 값이여야 함")
        out[name] = value
    return out

def _same_type(default, value):
    '''
        bool은 bool만, float 자리에는 int도 허용
    '''
    if isinstance(default, bool) or isinstance(value, bool):
        return type(default) is type(value)
    if isinstance(default, float):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))

def _check_alert(alert, errors):
    '''
        경고 기준 값의 범위 검사. 타입이 틀린 값은 _merge가 이미 알렸으므로 숫자만 봄
    '''
    for name, ok, why in ALERT_RANGES:
        v = alert[name]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        if not ok(v):
            errors.append(f"alert.{name}: {why}")

def _required(cfg):
    '''
        비어 있으면 안 되는 값 목록
    '''
    need = ["worker", "source.name", "source.url"]
    if cfg["upload"]["enabled"]:
        need += ["upload.bucket", "upload.prefix", "upload.aws_profile"]
    if cfg["broadcast"]["enabled"]:
        need += ["broadcast.ingest_endpoint", "broadcast.stream_key_param"]
    return need

def _get(cfg, dotted):
    for part in dotted.split("."):
        cfg = cfg[part]
    return cfg

def parse_config(data, env = None):
    '''
        TOM:을 읽은 dict -> 기본값을 채우고 점검한 설정 dict
    '''
    env = os.environ if env is None else env
    errors = []
    cfg = _merge(DEFAULTS, data, "", errors)
    for name in _required(cfg):
        value = _get(cfg, name)
        if value is None or value == "":
            errors.append(f"{name}: 빠짐")
        elif isinstance(value, str) and "<" in value:
            errors.append(f"{name}: 예시 값 (<...>)을 실제 값으로 바꿔야 함")
    prefix = cfg["upload"]["prefix"]
    _check_alert(cfg["alert"], errors)
    if isinstance(prefix, str) and prefix and (not prefix.endswith("/") or prefix.startswith("/")):
        errors.append("upload.prefix: smoke-live/<camera>/ 모양 (\"/\"로 끝나고 \"/\"로 시작하지 않음)")
    if errors:
        raise ConfigError("설정 오류\n- " + "\n- ".join(errors))
    if not cfg["spool"]["dir"]:
        cfg["spool"]["dir"] = str(default_spool(env, prefix))
    return cfg

def camera_of(prefix):
    '''
        업로드 접두어 smoke-live/<camera>/ -> 카메라 id. 접두어가 없으면 ""
    '''
    return prefix.rstrip("/").split("/")[-1] if prefix else ""

def default_spool(env, prefix):
    '''
        기본 대기열 폴더 %LOCALAPPDATA%\\smoke-live\\spool\\<camera>
        대기열에는 접두어 없는 경로만 남으므로 카메라마다 폴더를 나눔
    '''
    base = Path(env.get("LOCALAPPDATA", Path.home())) / "smoke-live" / "spool"
    camera = camera_of(prefix)
    return base / camera if camera else base

def load_config(path, env = None):
    '''
        설정 파일 경로 -> 설정 dict
    '''
    with open(path, "rb") as f:
        return parse_config(tomllib.load(f), env)