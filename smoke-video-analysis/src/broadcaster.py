'''
- 그린 프레임을 ffmpeg 표준 입력으로 넘겨 IVS로 송출
    - H.264 Main, CBR 2.5 Mbps, 키프레임 2초, YUV420P, 무음 AAC 128k 48kHz, RTMPS
- 프레임 대기열이 차면 오래된 프레임을 버림
- 송출 키는 작업자 시작 때 SSM에서 한 번 읽어 메모리에만 둠
'''
import subprocess
import threading
from collections import deque

STOP = object()

def ffmpeg_args(video, ingest, key, ffmpeg = "ffmpeg"):
    '''
        video: 설정의 [video] (width, height, fps, bitrate_kbps)
        ingest: IVS 수신 서버 이름
        key: 송출 키
    '''
    w, h, fps, kbps = video["width"], video["height"], video["fps"], video["bitrate_kbps"]
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-use_wallclock_as_timestamps", "1",                    # 들어온 시각으로 시각 표시
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-i", "-",                                 # 입력 1: OpenCV 프레임
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",                            # 입력 2: 무음 소리
            "-map", "0:v", "-map", "1:a",                                                                       # 영상은 1번, 소리는 2번 입력
            "-c:v", "libx264", "-profile:v", "main", "-preset", "veryfast", "-tune", "zerolatency",             # H.264, 빠른 인코딩
            "-pix_fmt", "yuv420p", "-fps_mode", "cfr", "-r", str(fps),                                          # 일정한 fps로 
            "-b:v", f"{kbps}k", "-minrate", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k",     # CBR
            "-g", str(fps * 2), "-keyint_min", str(fps * 2), "-sc_threshold", "0",                              # 키프레임 2초마다 고정
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",                                                      # 소리 AAC 128k 48khz
            "-f", "flv", f"rtmps://{ingest}:443/app/{key}"]                                                     # IVS 수신 주소

def null_args(video, ffmpeg = "ffmpeg"):
    '''
        측정용: 송출과 같은 인코딩을 하고 결과는 버림
    '''
    return ffmpeg_args(video, "", "", ffmpeg)[:-3] + ["-f", "null", "-"]

def mask_args(args):
    '''
        로그용: 송출 키가 들어간 마지막 주소를 가림
    '''
    *rest, url = args
    return " ".join(rest + [url.rsplit("/", 1)[0] + "/***"])

class FrameQueue:
    '''
        가장 최근 max_len개만 남는 프레임 대기열
    '''
    def __init__(self, max_len = 30):
        self._q = deque(maxlen = max_len)   # maxlen이면 넣을 때 오래된 것이 자동으로 빠짐
        self._cv = threading.Condition()           # 넣었다고 알려주는 신호
        self.dropped = 0                           # 버린 프레임 수

    def put(self, item):
        with self._cv:
            if len(self._q) == self._q.maxlen:     # 꽉 찼으면 하나가 버려짐
                self.dropped += 1   
            self._q.append(item)                   # 기다리는 쪽을 깨움
            self._cv.notify()

    def get(self, timeout = 1.0):
        '''
            가장 오래된 하나를 꺼냄. timeout초 안에 없으면 None
        '''
        with self._cv:
            if not self._q:
                self._cv.wait(timeout)
            return self._q.popleft() if self._q else None

class Broadcaster:
    '''
        make_args() -> ffmpeg 인자. popen: subprocess.Popen 자리
        start/stop/push/alive/ensure. 프레임 쓰기는 별도 스레드
    '''
    def __init__(self, make_args, size = (1280, 720), max_len = 30, popen = subprocess.Popen, log = print):
        self.make_args, self.size, self.max_len, self.popen, self.log = make_args, size, max_len, popen, log
        self.proc, self.queue, self.writer = None, None, None

    def alive(self):
        '''
            ffmpeg가 돌고 있는지
        '''
        return self.proc is not None and self.proc.poll() is None   # poll()이 None이면 아직 실행중

    def start(self):
        args = self.make_args()
        self.log(f"[송출 시작: {mask_args(args)}]")
        self.queue = FrameQueue(self.max_len)
        self.proc = self.popen(args, stdin = subprocess.PIPE, stdout= subprocess.DEVNULL, stderr = subprocess.DEVNULL)
        self.writer = threading.Thread(target = self._write, args = (self.proc, self.queue), daemon = True)
        self.writer.start()

    def push(self, frame):
        '''
            송출 중이면 프레임을 대기열에 넣고 True, 아니면 False
        '''
        if not self.alive():
            return False
        if (frame.shape[1], frame.shape[0]) != self.size:                               # 720p가 아니면 맞춤
            import cv2
            frame = cv2.resize(frame, self.size, interpolation =cv2.INTER_AREA)
        self.queue.put(frame)
        return True

    def stop(self, timeout = 5.0):
        if self.proc is None:
            return 
        proc, queue = self.proc, self.queue
        self.proc = None
        queue.put(STOP)
        self.writer.join(timeout)
        try:
            proc.stdin.close()
            proc.wait(timeout)
        except Exception:
            proc.kill()
        self.log(f"[송출] 멈춤 (버린 프레임 {queue.dropped}개)")

    def ensure(self, on):
        '''
            decide 결과를 따름: 켜야 하는데 죽어 있으면 시작, 꺼야 하는데 돌고 있으면 멈춤
        '''
        if on and not self.alive():
            if self.proc is not None:
                self.log("[송출] ffmpegr가 멈춰 다시 시작")
                self.stop()
            self.start()
        elif not on and self.proc is not None:
            self.stop()

    @staticmethod
    def _write(proc, queue):
        '''
            대기열의 프레임을 ffmpeg 표준 입력에 사용. STOP을 받거나 ffmpeg이 죽으면 끝
        '''
        while True:
            frame = queue.get(timeout = 1.0)
            if frame is STOP:
                return
            if frame is None:
                if proc.poll() is not None:
                    return 
                continue
            try:
                proc.stdin.write(frame.tobytes())
            except (BrokenPipeError, OSError, ValueError):
                return

def ssm_stream_key(profile, param):
    '''
        SSM SecureString에서 송출 키를 읽음
    '''
    import boto3
    ssm = boto3.Session(profile_name = profile).client("ssm")
    return ssm.get_parameter(Name = param, WithDecryption = True)["Parameter"]["Value"]

