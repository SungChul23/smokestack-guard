'''
- Youtube 라이브 페이지 주소 -> 영상 (HLS) 주소를 얻고, 프레임의 원본 시각을 계산
- 영상 주소는 약 6시간 뒤 만료되므로 주소 안의 만료 시각을 읽어 30분 전에 새로 얻음
- 재생목록에는 첫 조각에만 원본 시각이 있음
- OpenCV는 재생목록 끝에서 3번째 조각부터 읽음 -> 프레임 시각 - 그 조각의 원본 시각 + 재생 위치
'''
import re
import subprocess
from datetime import datetime
from urllib.parse import urlsplit

POS_MSEC = 0

# 만료 시각 찾기: 경로 "/expire/123" 또는 쿼리 "?expire=123"
EXPIRE = re.compile(r"/expire/(\d+)(?:/|$)|[?&]expire=(\d+)")

def parse_expire(url):
    '''
        영상 주소의 만료 시각. 없으면 None
    '''
    m = EXPIRE.search(url)                  # 주소에서 만료 부분 찾기
    return int(m.group(1) or m.group(2)) if m else None        # 경로형, 쿼리형 중 찾은 쪽 숫자

def refresh_at(expire, now, margin = 1800, default = 3600, min_wait = 60):
    '''
        새 주소로 다시 연결할 시각: 만료 margin초 전. 만료를 모르면 default초 뒤. 너무 이르면 min_wait초 뒤
    '''
    if expire is None:                              # 만료 시각을 모르면
        return now + default                        # 1시간 뒤에 새로 얻음
    return max(expire - margin, now + min_wait)     # 만료 30분 전, 단 지금부터 최소 1분 뒤

def mask_url(url):
    '''
        로그용: 주소의 경로, 쿼리(키 포함)를 지우고 서버 이름만 남김
    '''
    p = urlsplit(url)                                           # 주소를 부분별로 나눔
    return f"{p.scheme}://{p.netloc}/..." if p.netloc else "..."     # https://서버/...만 남김

def parse_playlist(text):
    '''
        HLS 재생목록 -> {"seq": 첫 조각 번호, "pdt": 첫 조각 원본 시각, "durations": 조각 길이 목록}
    '''
    seq, pdt, durations = None, None, []                                    # 못 찾으면 none, 조각 길이는 빈 목록
    for line in text.splitlines():                                                            # 재생목록을 한 줄씩
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):                                         # 첫 조각 번호 (새 조각이 붙으면 바뀜)
            seq = int(line.split(":", 1)[1])                                                   
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:") and pdt is None:                    # 첫 원본 시각만
            pdt = datetime.fromisoformat(line.split(":", 1)[1].strip()).timestamp()    # ISO 문자열 -> epoch 초
        elif line.startswith("#EXTINF:"):                                                     # 조각 하나의 길이
            durations.append(float(line.split(":", 1)[1].split(",")[0]))
    return {"seq": seq, "pdt": pdt, "durations": durations}

def start_time(playlist, start_index = -3):
    '''
        OpenCV가 읽기 시작한 조각의 원본 시각(ffmpeg live_start_index 기본 -3). 모르면 None
    '''
    if playlist["pdt"] is None or not playlist["durations"]:                # 원본 시각이나 조각이 없으면 계산 불가
        return None
    n = len(playlist["durations"])                                     # 조각 수
    i = start_index if start_index >= 0 else max(0, n + start_index)   # -3이면 6 - 3 = 3번째 조각
    return playlist["pdt"] + sum(playlist["durations"][:min(i, n)])         # 첫 조각 시작 + 앞 조각 길이 

class FrameClock:
    '''
        프레임의 원본 시각. 연결할 때마다 새로 생성
        start_t가 있으면 시작 조각 원본 시각 + 재생 위치
        없으면 받은 시각 - 평균 지연으로 근사
    '''
    def __init__(self, start_t, mean_lag = 30.0):
        self.start_t, self.mean_lag = start_t, mean_lag                                         # 시작 조각 시각, 근사용 평균 지연
        self.source = "receive" if start_t is None else "stream"    # 기록의 time_source 값

    def t(self, pos_msec, recv_now):
        '''
            pos_msec: OpenCV 재생 위치 (CAP_PROP_POS_MSEC), recv_now: 프레임을 받은 시각
        '''
        if self.start_t is None:                # 원본 시각을 모르면
            return recv_now - self.mean_lag     # 받은 시각에서 평균 지연을 뺌
        return self.start_t + pos_msec / 1000   # 시작 조각 시각 + 재생 위치

def resolve_hls(page_url, runners):
    '''
        runners: [(이름, 함수)] 순서대로 시도. 함수(page_url) -> 영상 주소, 실패하면 예외 또는 빈 문자열
        -> (이름, 영상 주소). 모두 실패하면 RuntimeError
    '''
    failed = []                                                         # 실패한 도구와 이유
    for name, run in runners:                                                 # streamlink -> yt-dlp 순서
        try:                                                                    
            url = (run(page_url) or "").strip()          # 도구 실행, 앞뒤 공백, 줄바꿈 제거
        except Exception as e:                                                # 도구가 없거나 실패
            failed.append(f"{name}: {type(e).__name__}")                      # 오류 종류만 남김              
            continue                                                          # 다음 도구로
        if url.startswith("http"):                                            # 주소를 얻었다면
            return name, url                                                  # 성공한 도구 이름과 주소
        failed.append(f"{name}: 주소 없음")                                   # 실행은 했지만 주소가 비어 있는 경우
    raise RuntimeError("영상 주소를 얻지 못함 (" + ",".join(failed) + ")")     # 모두 실패

def open_stream(page_url, runners, fetch, open_cap, start_index = -3, tries = 3, mean_lag = 30.0):
    '''
        영상 주소를 얻어 열고, 원본 시각을 맞춤 -> (cap, FrameClock, 만료 시각, 도구 이름)
        fetch(url) -> 재생목록 문자열, open_cap(url) -> videoCapture 같은 객체
        여는 사이에 재생목록이 바뀌면 어느 조각부터 읽는지 모르므로 다시 엶
    '''
    name, url = resolve_hls(page_url, runners)                          # 영상 주소 얻기
    expire = parse_expire(url)                                                        # 주소의 만료 시각
    cap = None
    for i in range(tries):                                                                        # 최대 3번 시도
        before = parse_playlist(fetch(url))                                       # 열기 직전 재생목록
        cap = open_cap(url)                                                                  # OpenCV로 열기
        if cap is None or not cap.isOpened():                                                     # 열지 못한다면
            raise RuntimeError(f"영상을 열지 못함 ({mask_url(url)})")                              # 서버 이름만 알림
        after = parse_playlist(fetch(url))                                        # 연 직후 재생목록
        if before["seq"] is not None and before["seq"] == after["seq"]:                           # 그 사이 새 조각이 없으면
            return cap, FrameClock(start_time(before, start_index), mean_lag), expire, name       # 시작 조각이 확실
        if i < tries - 1:                                                                         # 마지막 시도가 아니면
            cap.release()                                                                         # 닫고 다시 엶
    return cap, FrameClock(None, mean_lag), expire, name                                          # 계속 바뀌면 받은 시각으로 근사

def streamlink_runner(exe = "streamlink", quality = "720p, best", timeout = 60):
    '''
        streamlink로 영상 주소를 얻는 함수를 만듦 (720p, 없으면 가장 좋은 화질)
    '''
    def run(page_url):
        r = subprocess.run([exe, "--stream-url", page_url, quality], 
                           capture_output = True, text = True, timeout = timeout)              # 주소만 출력하게 실행
        if r.returncode != 0:                                                                  # 실패하면
            raise RuntimeError("streamlink 실패")                                              # 출력 내용은 넣지 않음
        return r.stdout                                                                        # 출력 = 영상 주소
    return run

def ytdlp_runner(exe = "yt-dlp", fmt = "best[height <= 720]", timeout = 60):
    '''
        yt-dlp로 영상 주소 얻는 함수르 만듦
    '''
    def run(page_url):
        r = subprocess.run([exe, "-g", "-f", fmt, page_url], capture_output = True, text = True, 
                           timeout = timeout)                   # -g: 주소만 출력, -f: 720p 이하
        if r.returncode != 0:                                   # 실패하면
            raise RuntimeError("yt-dlp 실패")
        return r.stdout.splitlines()[0] if r.stdout else ""     # 첫 줄이 영상 주소
    return run

def http_fetch(timeout = 20):
    '''
        재생목록을 받는 함수 
    '''
    import urllib.request
    def fetch(url):
        with urllib.request.urlopen(url, timeout = timeout) as r:   # 주소에 요청
            return r.read().decode("utf-8")                         # 바이트 -> 문자열
    return fetch

class LiveConnection:
    '''
        VideoCapture를 감싸 원본 시각과 다시 열 시각을 붙임
    '''
    def __init__(self, cap, clock, refresh_t):
        self.cap, self.clock, self.refresh_t = cap, clock, refresh_t    # 영상, 시각 계산, 갱신 시각
        self.time_source = clock.source                                           # "stream" 또는 "receive"

    def isOpened(self):
        return self.cap.isOpened()                                          # 감싼 영상에 그대로 물어봄

    def read(self):
        return self.cap.read()                                              # 성공 여부, 프레임

    def release(self):
        self.cap.release()                                                  # 연결 닫기

    def stamp(self, recv_now):
        '''
            방금 읽은 프레임의 원본 시각
        '''
        return self.clock.t(self.cap.get(POS_MSEC), recv_now)               # 재생 위치로 계산

class LiveOpener:
    '''
        read_loop의 open_cap 자리에 넣는 함수 객체: 부를 때마다 새 주소를 얻어 LiveConnection을 돌려줌
        실패하면 None. 마지막 연결의 time_source를 기억
    '''
    def __init__(self, page_url, runners, fetch, open_cap, now, margin = 1800, mean_lag = 30.0, log = print):
        self.page_url, self.runners, self.fetch, self.open_cap = page_url, runners, fetch, open_cap
        self.now, self.margin, self.mean_lag, self.log = now, margin, mean_lag, log
        self.time_source = "receive"  

    def __call__(self):
        try:
            cap, clock, expire, name = open_stream(self.page_url, self.runners, self.fetch, self.open_cap,
                                                   mean_lag = self.mean_lag)
        except Exception as e:
            self.log(f"[수신] 연결 실패: {e}")
            return None
        now = self.now()
        conn = LiveConnection(cap, clock, refresh_at(expire, now, margin = self.margin))
        self.time_source = conn.time_source
        left = "모름" if expire is None else f"{(expire - now) / 3600:.1f}시간 뒤"
        self.log(f"[수신] {name} 연결, 시각 {conn.time_source}, 주소 만료 {left}, "
                 f"{(conn.refresh_t - now) / 60:.0f}분 뒤 갱신 예정")
        return conn