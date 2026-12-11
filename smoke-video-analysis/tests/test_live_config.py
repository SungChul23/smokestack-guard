from pathlib import Path

import pytest

from src.live_config import ConfigError, camera_of, load_config, parse_config

BASE = {"worker": "lab-pc", "source": {"name": "frissewind-kooks1", "url": "https://www.youtube.com/watch?v=abc"}}
ENV = {"LOCALAPPDATA": "C:/Users/me/AppData/Local"}

def errors_of(data):
    with pytest.raises(ConfigError) as e:
        parse_config(data, ENV)
    return str(e.value)

# 필수 값만 적어도 나머지는 기본값으로 채움 (대기열은 저장소 밖 %LOCALAPPDATA%)
def test_defaults():
    cfg = parse_config(BASE, ENV)
    assert cfg["model"]["name"] == "S07" and cfg["model"]["conf"] == 0.15
    assert cfg["rules"] == {"fps": 2, "n_on": 3, "m_off": 4, "thr_on": 0.01, "max_gap": 10}
    assert cfg["upload"]["enabled"] is False and cfg["upload"]["aws_profile"] == "smoke-worker"
    assert cfg["control"]["linger_seconds"] == 180 and cfg["spool"]["max_age_hours"] == 24
    assert cfg["upload"]["prefix"] == "" and Path(cfg["spool"]["dir"]) == Path("C:/Users/me/AppData/Local/smoke-live/spool")

# 적은 값은 기본값보다 우선, 기본값 dict는 바뀌지 않음
def test_override():
    cfg = parse_config({**BASE, "rules": {"fps": 1}, "model": {"conf": 0.2}, "spool": {"dir": "D:/spool"}}, ENV)
    assert cfg["rules"]["fps"] == 1 and cfg["rules"]["n_on"] == 3
    assert cfg["model"]["conf"] == 0.2 and cfg["spool"]["dir"] == "D:/spool"
    assert parse_config(BASE, ENV)["rules"]["fps"] == 2

# 필수 값이 빠지면 무엇이 빠졌는지 모두 알림
def test_missing():
    msg = errors_of({"source": {"name": "kooks1"}})
    assert "worker: 빠짐" in msg and "source.url: 빠짐" in msg

# 켠 기능에 필요한 값: 업로드는 버킷, 송출은 수신 주소·SSM 이름
def test_required_when_enabled():
    msg = errors_of({**BASE, "upload": {"enabled": True}, "broadcast": {"enabled": True}})
    assert "upload.bucket: 빠짐" in msg and "upload.prefix: 빠짐" in msg
    assert "broadcast.ingest_endpoint: 빠짐" in msg and "broadcast.stream_key_param: 빠짐" in msg

# 예시 값(<영상ID>)을 그대로 두면 거부
def test_placeholder():
    msg = errors_of({**BASE, "source": {"name": "k1", "url": "https://www.youtube.com/watch?v=<영상ID>"}})
    assert "source.url" in msg

# 오타(모르는 이름)와 타입 오류
def test_unknown_and_type():
    msg = errors_of({**BASE, "upload": {"aws_profle": "x"}, "rules": {"fps": "2"}, "upload_x": {}})
    assert "upload.aws_profle: 모르는 설정" in msg and "upload_x: 모르는 설정" in msg
    assert "rules.fps: int" in msg
    assert errors_of({**BASE, "upload": {"enabled": "yes"}}).count("upload.enabled") == 1
    assert parse_config({**BASE, "model": {"conf": 1}}, ENV)["model"]["conf"] == 1      # float 자리에 int 허용

# 비밀값 거부: 이름에 key·secret·token, 키처럼 보이는 값. SSM 이름(_param)은 허용
def test_rejects_secrets():
    msg = errors_of({**BASE, "upload": {"access_key": "x"}, "broadcast": {"stream_key": "x"}})
    assert "upload.access_key" in msg and "broadcast.stream_key" in msg
    assert "source.name" in errors_of({**BASE, "source": {"name": "AKIA" + "A" * 16, "url": "https://y"}})
    assert "broadcast.ingest_endpoint" in errors_of(
        {**BASE, "broadcast": {"ingest_endpoint": "rtmps://a.live-video.net:443/app/sk_ap-northeast-2_abcdefgh"}})
    assert "stream_key_param" in errors_of({**BASE, "broadcast": {"stream_key_param": "sk_ap-northeast-2_abcdefgh"}})
    cfg = parse_config({**BASE, "broadcast": {"enabled": True, "ingest_endpoint": "b2c9.global-contribute.live-video.net",
                                              "stream_key_param": "/tms/smoke-live/ivs-stream-key"}}, ENV)
    assert cfg["broadcast"]["stream_key_param"] == "/tms/smoke-live/ivs-stream-key"

# 예시 파일은 그대로 읽힘 (실제 설정 파일의 틀)
def test_example_file():
    path = Path(__file__).resolve().parents[1] / "config" / "live_worker.example.toml"
    with pytest.raises(ConfigError) as e:                                # 예시의 <영상ID>만 걸림
        load_config(path, ENV)
    assert str(e.value).count("\n- ") == 1 and "source.url" in str(e.value)

# 실제 파일 읽기
def test_load_config(tmp_path):
    p = tmp_path / "w.toml"
    p.write_text('worker = "lab-pc"\n[source]\nname = "k1"\nurl = "https://y"\n[rules]\nfps = 1\n', encoding = "utf-8")
    assert load_config(p, ENV)["rules"]["fps"] == 1

# 대기열 기본 폴더는 카메라마다 따로
def test_spool_per_camera():
    dirs = [parse_config({**BASE, "upload": {"prefix": f"smoke-live/{c}/"}}, ENV)["spool"]["dir"] for c in ("kooks1", "kooks2")]
    assert [Path(x) for x in dirs] == [Path("C:/Users/me/AppData/Local/smoke-live/spool/kooks1"),
                                       Path("C:/Users/me/AppData/Local/smoke-live/spool/kooks2")]
    cfg = parse_config({**BASE, "upload": {"prefix": "smoke-live/kooks1/"}, "spool": {"dir": "D:/spool"}}, ENV)
    assert cfg["spool"]["dir"] == "D:/spool"  

# 접두어는 "/"로 끝나야 함
def test_prefix_shape():
    assert "upload.prefix" in errors_of({**BASE, "upload": {"prefix": "smoke-live/kooks1"}})
    assert "upload.prefix" in errors_of({**BASE, "upload": {"prefix": "/smoke-live/kooks1/"}})

# 경고 설정이 없으면 기본값: 꺼짐, 10초, 1%, 10분
def test_alert_defaults():
    cfg = parse_config(BASE, ENV)
    assert cfg["alert"] == {"enabled": False, "min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}

# 적은 값이 기본값보다 우선, float 자리에 int도 허용
def test_alert_override():
    cfg = parse_config({**BASE, "alert": {"enabled": True, "min_duration_s": 15, "cooldown_min": 0}}, ENV)
    assert cfg["alert"]["enabled"] is True and cfg["alert"]["min_duration_s"] == 15
    assert cfg["alert"]["cooldown_min"] == 0
    assert cfg["alert"]["min_max_area_pct"] == 1.0

# 범위 검사: 지속 > 0, 0 , 면적 <= 100, 쿨다운 >= 0
def test_alert_ranges():
    assert "alert.min_duration_s" in errors_of({**BASE, "alert": {"min_duration_s": 0}})
    assert "alert.min_max_area_pct" in errors_of({**BASE, "alert": {"min_max_area_pct": 0}})
    assert "alert.min_max_area_pct" in errors_of({**BASE, "alert": {"min_max_area_pct": 100.5}})
    assert "alert.cooldown_min" in errors_of({**BASE, "alert": {"cooldown_min": -1}})
    assert parse_config({**BASE, "alert": {"min_max_area_pct": 100}}, ENV)["alert"]["min_max_area_pct"] == 100

# 받는 사람 이메일은 작업자 설정에 두지 않음
def test_alert_to_email():
    assert "alert.email: 모르는 설정" in errors_of({**BASE, "alert": {"email": "x"}})

# 카메라 ID = 업로드 접두어의 마지막 부분
def test_camera_of():
    assert camera_of("smoke-live/kooks2/") == "kooks2"
    assert camera_of("smoke-live/hoogovens67/") == "hoogovens67"
    assert camera_of("") == "" 