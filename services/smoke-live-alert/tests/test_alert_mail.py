from datetime import datetime, timezone

from alert_mail import build_mail

# 계약(contracts/alert-record.md) 예시 기록
REC = {
    "schema_version": 1, "type": "alert",
    "alert_id": "kooks2-pc-20261210T010000Z#7", "event_id": "kooks2-pc-20261210T010000Z#7",
    "run_id": "kooks2-pc-20261210T010000Z", "camera": "kooks2", "source": "Tata - Kooksfabriek 2",
    "start_at": "2026-12-10T07:39:31.500Z", "alert_at": "2026-12-10T07:39:41.500Z",
    "duration_s": 10.0, "max_area": 3.42, "conf_max": 0.611,
    "snapshot": "snapshots/kooks2-pc-20261210T010000Z_7_alert.jpg",
    "suppressed_since_last": 2, "time_source": "stream",
    "model": {"name": "S07", "conf": 0.30},
    "rule": {"min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}}

PHOTO = "https://signed.example/photo"
DASH = "https://dashboard.example/cctv"
NOW = datetime(2026, 12, 10, 7, 39, 44, tzinfo = timezone.utc).timestamp()   # 경고 3초 뒤 보냄

# 계약 예시와 글자까지 같은 제목·본문
def test_contract_example():
    subject, body = build_mail(REC, PHOTO, DASH, NOW)
    assert subject == "[연기 경고] Tata - Kooksfabriek 2 16:39"
    assert body == (
        "Tata - Kooksfabriek 2 카메라에서 연기가 10초 이상 이어졌습니다.\n"
        "\n"
        "- 카메라: Tata - Kooksfabriek 2 (kooks2)\n"
        "- 연기 시작: 2026-12-10 16:39:31 (한국 시간)\n"
        "- 경고 시각: 2026-12-10 16:39:41 (한국 시간)\n"
        "- 지속 시간: 10.0초 (경고 시점)\n"
        "- 최대 면적: 3.42% (화면 대비)\n"
        "- 지난 경고 이후 추가 경고: 2건\n"
        "- 모델: S07 (conf 0.30) / 경고 기준: 10초 이상, 면적 1% 이상, 카메라별 10분에 1통\n"
        "\n"
        "사진 (1시간 동안 열림): https://signed.example/photo\n"
        "관제 화면: https://dashboard.example/cctv\n"
        "\n"
        "연구 시연용 자동 경고입니다. 수증기·비·안개에 반응할 수 있습니다.\n"
        "영상 제공: Frisse Wind.nu\n"
        "경고 ID: kooks2-pc-20261210T010000Z#7")

# 한국 시간 = UTC + 9시간, 자정을 넘으면 날짜도 바뀜
def test_kst_midnight():
    rec = {**REC, "start_at": "2026-12-10T15:29:50.000Z", "alert_at": "2026-12-10T15:30:00.000Z"}
    subject, body = build_mail(rec, PHOTO, DASH, NOW + 8 * 3600)
    assert subject.endswith(" 00:30")
    assert "- 경고 시각: 2026-12-11 00:30:00 (한국 시간)" in body
    assert "- 연기 시작: 2026-12-11 00:29:50 (한국 시간)" in body

# 추가 경고가 0건이면 그 줄을 뺌
def test_no_suppressed_line():
    _, body = build_mail({**REC, "suppressed_since_last": 0}, PHOTO, DASH, NOW)
    assert "추가 경고" not in body

# 사진이 없으면 "사진: 없음", 관제 화면 주소가 비면 그 줄을 뺌
def test_no_photo_no_dashboard():
    _, body = build_mail(REC, None, "", NOW)
    assert "사진: 없음 (관제 화면에서 확인)" in body and "열림" not in body
    assert "관제 화면:" not in body

# 쿨다운 0이면 "쿨다운 없음", 기준값은 불필요한 0 없이
def test_rule_text():
    rec = {**REC, "rule": {"min_duration_s": 15.0, "min_max_area_pct": 2.5, "cooldown_min": 0}}
    _, body = build_mail(rec, PHOTO, DASH, NOW)
    assert body.startswith("Tata - Kooksfabriek 2 카메라에서 연기가 15초 이상 이어졌습니다.\n")
    assert "경고 기준: 15초 이상, 면적 2.5% 이상, 쿨다운 없음" in body

# 사진 유효 시간: 3600의 배수면 N시간, 아니면 N분
def test_photo_valid_text():
    _, body = build_mail(REC, PHOTO, DASH, NOW, photo_seconds = 1800)
    assert "사진 (30분 동안 열림): " in body

# 보낸 시각이 경고보다 5분 넘게 늦으면 첫 줄 뒤에 지연 문구
def test_late_notice():
    _, body = build_mail(REC, PHOTO, DASH, NOW + 7 * 60)    # 경고 뒤 약 7분 3초
    lines = body.split("\n")
    assert lines[1] == "(업로드 지연으로 7분 늦게 보냄)"
    _, body = build_mail(REC, PHOTO, DASH, NOW + 4 * 60)    # 4분 3초면 문구 없음
    assert "지연" not in body

# 제목은 100자 이하 (SNS 제한)
def test_subject_limit():
    subject, _ = build_mail({**REC, "source": "가" * 200}, PHOTO, DASH, NOW)
    assert len(subject) <= 100