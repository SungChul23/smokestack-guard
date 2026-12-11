'''
- 경고 기록 하나 -> 경고 메일 (제목, 본문) 
- SNS 이메일은 일반 텍스트만 됨. 사진은 링크로
- 표준 라이브러리만. 시간대는 고정 + 9시간
'''
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours = 9))
LATE_S = 300
SUBJECT_MAX = 100
HEAD = "[연기 경고] "

def _parse(iso):
    '''
        "2026-12-10T07:39:41.500Z" -> UTC datetime
    '''
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%fz").replace(tzinfo = timezone.utc)

def _kst(iso, fmt = "%Y-%m-%d %H:%M:%S"):
    '''
        기록의 UTC 시각 -> 한국 시간 문자열
    '''
    return _parse(iso).astimezone(KST).strftime(fmt)

def _num(v):
    '''
        기준값 표기: 불필요한 0 없이 (10.0 -> "10", 2.5 -> "2.5")
    '''
    return f"{float(v):g}"

def _valid_text(seconds):
    '''
        사진 링크 유효 시간: 3600의 배수면 N시간, 아니면 N분
    '''
    return f"{seconds // 3600}시간" if seconds % 3600 == 0 else f"{seconds // 60}분"

def build_mail(record, photo_url, dashboard_url, now, photo_seconds = 3600):
    '''
        record: 경고 기록 dict, photo_url: 사진 서명 URL 또는 None, dashboard_url: 관제 화면 주소 또는 ""
        now: 보내는 시각 (epoch 초) -> (제목, 본문)
    '''
    rule, model, src = record["rule"], record["model"], record["source"]
    tail = " " + _kst(record["alert_at"], "%H:%M")
    room = SUBJECT_MAX - len(HEAD) - len(tail)
    subject = HEAD + src[:room] + tail
    cooldown = "쿨다운 없음" if rule["cooldown_min"] == 0 else f"카메라별 {_num(rule['cooldown_min'])}분에 1통"
    lines = [f"{src} 카메라에서 연기가 {_num(rule['min_duration_s'])}초 이상 이어졌습니다."]
    delay = now - _parse(record["alert_at"]).timestamp()
    if delay > LATE_S:
        lines.append(f"(업로드 지연으로 {int(delay // 60)}분 늦게 보냄)")
    lines += ["",
              f"- 카메라: {src} ({record['camera']})",
              f"- 연기 시작: {_kst(record['start_at'])} (한국 시간)",
              f"- 경고 시각: {_kst(record['alert_at'])} (한국 시간)",
              f"- 지속 시간: {record['duration_s']:.1f}초 (경고 시점)",
              f"- 최대 면적: {record['max_area']:.2f}% (화면 대비)"
              ]
    if record["suppressed_since_last"] > 0:
       lines.append(f"- 지난 경고 이후 추가 경고: {record['suppressed_since_last']}건")
    lines.append(f"- 모델: {model['name']} (conf {model['conf']:.2f}) / 경고 기준: "
                 f"{_num(rule['min_duration_s'])}초 이상, 면적 {_num(rule['min_max_area_pct'])}% 이상, {cooldown}")
    lines.append("")
    if photo_url:
        lines.append(f"사진 ({_valid_text(photo_seconds)} 동안 열림): {photo_url}")
    else:
        lines.append("사진: 없음 (관제 화면에서 확인)")
    if dashboard_url:
        lines.append(f"관제 화면: {dashboard_url}")
    lines += ["",
              "연구 시연용 자동 경고입니다. 수증기·비·안개에 반응할 수 있습니다.",
              "영상 제공: Frisse Wind.nu",
              f"경고 ID: {record['alert_id']}"]
    return subject, "\n".join(lines)