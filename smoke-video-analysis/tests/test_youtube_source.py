from datetime import datetime, timezone
import pytest
from src.youtube_source import FrameClock, mask_url, open_stream, parse_expire, parse_playlist, refresh_at, resolve_hls, start_time, LiveOpener

T0 = datetime(2026, 12, 7, 9, 45, 38, 277000, tzinfo = timezone.utc).timestamp()
URL = "https://rr1.googlevideo.com/videoplayback/id/abc/expire/1765122338/ei/xyz/sig/SECRET/playlist/index.m3u8"

def playlist(seq, n = 6, pdt = "2026-12-07T09:45:38.277+00:00"):
    '''
        실제 재생목록과 같은 모양
    '''
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:5", f"#EXT-X-MEDIA-SEQUENCE:{seq}", "#EXT-X-DISCONTINUITY-SEQUENCE:0"]
    if pdt:
        lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{pdt}")
    for i in range(n):
        lines += ["#EXTINF:5.0,", f"https://rr1.googlevideo.com/sq/{seq + i}/file.ts"]
    return "\n".join(lines) + "\n"

# 만든 시각: 경로 또는 쿼리. 없으면 None
def test_parse_expire():
    assert parse_expire(URL) == 1765122338
    assert parse_expire("https://a.googlevideo.com/videoplayback?expire=1765122338&ei=x") == 1765122338
    assert parse_expire("https://example.com/live.m3u8") is None

# 다시 연결할 시각: 만료 30분 전, 모르면 1시간 뒤, 이미 지났으면 1분 뒤
def test_refresh_at():
    now = 1765100738
    assert refresh_at(now + 6 * 3600, now) == now + 6 * 3600 - 1800
    assert refresh_at(None, now) == now + 3600
    assert refresh_at(now + 600, now) == now + 60

# 로그용 주소: 서버 이름만
def test_mark_url():
    assert mask_url(URL) == "https://rr1.googlevideo.com/..."
    assert "SECRET" not in mask_url(URL) and "expire" not in mask_url(URL)

# 재생목록 읽기: 첫 조각 번호, 첫 조각 원본 시각, 조각 길이
def test_parse_playlist():
    pl = parse_playlist(playlist(1071381))
    assert pl["seq"] == 1071381 and pl["durations"] == [5.0] * 6
    assert pl["pdt"] == pytest.approx(T0)
    assert parse_playlist(playlist(5, pdt = None))["pdt"] is None

# 읽기 시작 조각의 원본 시각: 끝에서 3번째, 조각이 적으면 첫 조각
def test_start_time():
    assert start_time(parse_playlist(playlist(1, n = 6))) == pytest.approx(T0 + 15)
    assert start_time(parse_playlist(playlist(1, n = 6)), start_index = 0) == pytest.approx(T0)
    assert start_time(parse_playlist(playlist(1, n = 2))) == pytest.approx(T0)
    assert start_time(parse_playlist(playlist(1, pdt = None))) is None

# 프레임 시각: 원본 시각이 있으면 시작 시각 + 재생 위치, 없으면 받은 시각 - 평균 지연
def test_frame_clock():
    c = FrameClock(T0 + 15)
    assert c.source == "stream" and c.t(2500, recv_now = 0) == pytest.approx(T0 + 17.5)
    r = FrameClock(None, mean_lag = 32)
    assert r.source == "receive" and r.t(2500, recv_now = T0 + 100) == pytest.approx(T0 + 68)

# 주소 얻기: streamlink가 실패하면 yt-dlp, 둘 다 실패하면 오류
def test_resolve_failback():
    def broken(page):
        raise OSError("no streamlink")
    assert resolve_hls("https://www.youtube.com/watch?v=x", [("streamlink", broken), ("yt-dlp", lambda p: URL + "\n")]) == ("yt-dlp", URL)
    assert resolve_hls("p", [("streamlink", lambda p: URL)])[0] == "streamlink"
    with pytest.raises(RuntimeError) as e:
        resolve_hls("p", [("streamlink", broken), ("yt-dlp", lambda p: "")])
    assert "streamlink: OSError" in str(e.value) and "yt-dlp: 주소 없음" in str(e.value)

class FakeCap:
    def __init__(self):
        self.released = False

    def isOpened(self):
        return True

    def release(self):
        self.released = True

def fake_fetch(seqs):
    '''
        부를 때마다 seqs의 다음 번호로 재생목록을 돌려줌
    '''
    it = iter(seqs)
    return lambda url: playlist(next(it))

# 여는 동안 재생목록이 그대로면 원본 시각을 맞춤
def test_open_stream_sync():
    caps = []
    cap, clock, expire, name = open_stream("p", [("streamlink", lambda p: URL)], 
                                           fake_fetch([7 ,7]), lambda u: caps.append(FakeCap()) or caps[-1])
    assert clock.source == "stream" and clock.start_t == pytest.approx(T0 + 15)
    assert expire == 1765122338 and name == "streamlink" and len(caps) == 1

# 여는 사이에 새 조각이 붙으면 다시 열고 계속 바뀌면 "receive"로 근사
def test_open_stream_retry():
    caps = []
    opener = lambda u: caps.append(FakeCap()) or caps[-1]
    cap, clock, _, _ = open_stream("p", [("s", lambda p: URL)], fake_fetch([7, 8, 8, 8]), opener)
    assert clock.source == "stream" and len(caps) == 2 and caps[0].released and not caps[1].released
    caps.clear()
    cap, clock, _, _ = open_stream("p", [("s", lambda p: URL)], fake_fetch([1, 2, 3, 4, 5, 6]), opener, tries = 3)
    assert clock.source == "receive" and len(caps) == 3 and cap is caps[-1] and not cap.released

class PosCap(FakeCap):
    '''
        재생 위치(ms)를 돌려주는 가짜 영상
    '''
    def __init__(self, pos = 0.0):
        super().__init__()
        self.pos = pos

    def get(self, prop):
        return self.pos if prop == 0 else 0.0

# 연결 객체: 원본 시각 = 시작 조각 시각 + 재생 위치, 갱신 시각 = 만료 30분 전
def test_live_opener_connection():
    now = 1765122338 - 6 * 3600
    logs = []
    opener = LiveOpener("p", [("streamlink", lambda p: URL)], fake_fetch([7, 7]), lambda u: PosCap(2500),
                        now = lambda: now, log = logs.append)
    conn = opener()
    assert conn.time_source == "stream" and opener.time_source == "stream"
    assert conn.stamp(recv_now = 0) == pytest.approx(T0 + 17.5)
    assert conn.refresh_t == 1765122338 - 1800
    assert "SECRET" not in " ".join(logs) and "갱신 예정" in logs[0]

# 주소를 못 얻으면 None (read_loop가 잠시 뒤 다시 부름), 로그에 주소 없음
def test_live_opener_failure():
    logs = []
    def broken(p):
        raise OSError("down")
    opener = LiveOpener("https://www.youtube.com/watch?v=x", [("streamlink", broken)], fake_fetch([]),
                        lambda u: PosCap(), now = lambda: 0, log = logs.append)
    assert opener() is None and "연결 실패" in logs[0] and "watch?v=x" not in logs[0]