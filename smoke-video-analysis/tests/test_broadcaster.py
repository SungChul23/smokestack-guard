import numpy as np

from src.broadcaster import Broadcaster, FrameQueue, ffmpeg_args, mask_args, null_args

VIDEO = {"width": 1280, "height": 720, "fps": 30, "bitrate_kbps": 2500}
KEY = "sk_ap-northeast-2_FAKEKEY123"

def value(args, flag):
    '''인자 목록에서 flag 바로 뒤 값'''
    return args[args.index(flag) + 1]

# ffmpeg 인자: H.264 Main, CBR 2.5 Mbps, 키프레임 2초, YUV420P, 무음 AAC, RTMPS 주소
def test_ffmpeg_args():
    a = ffmpeg_args(VIDEO, "abc.global-contribute.live-video.net", KEY)
    assert value(a, "-c:v") == "libx264" and value(a, "-profile:v") == "main"
    assert [value(a, f) for f in ["-b:v", "-minrate", "-maxrate", "-bufsize"]] == ["2500k", "2500k", "2500k", "5000k"]
    assert value(a, "-g") == "60" and value(a, "-pix_fmt") == "bgr24" and "yuv420p" in a
    assert value(a, "-s") == "1280x720" and value(a, "-r") == "30"
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in a
    assert value(a, "-c:a") == "aac" and value(a, "-b:a") == "128k" and value(a, "-ar") == "48000"
    assert a[-2:] == ["flv", f"rtmps://abc.global-contribute.live-video.net:443/app/{KEY}"]

# 로그용 인자에서 송출 키가 가려짐
def test_mask_args():
    s = mask_args(ffmpeg_args(VIDEO, "abc.live-video.net", KEY))
    assert KEY not in s and s.endswith("rtmps://abc.live-video.net:443/app/***")

# 대기열이 차면 오래된 프레임을 버림 (지연이 쌓이지 않음)
def test_frame_queue_drops_oldest():
    q = FrameQueue(max_len = 3)
    for i in range(5):
        q.put(i)
    assert [q.get(), q.get(), q.get()] == [2, 3, 4] and q.dropped == 2
    assert q.get(timeout = 0.01) is None

class FakeStdin:
    def __init__(self):
        self.data, self.closed = [], False
    def write(self, b):
        if self.closed:
            raise ValueError("closed")
        self.data.append(len(b))
    def close(self):
        self.closed = True

class FakeProc:
    '''가짜 ffmpeg: stdin에 쓴 바이트 수를 모음. dead=True면 죽은 것으로'''
    def __init__(self, args, **kw):
        self.args, self.stdin, self.dead = args, FakeStdin(), False
    def poll(self):
        return 1 if self.dead or self.stdin.closed else None
    def wait(self, timeout = None):
        return 0
    def kill(self):
        self.dead = True

def make(logs):
    procs = []
    def popen(args, **kw):
        procs.append(FakeProc(args, **kw))
        return procs[-1]
    b = Broadcaster(lambda: ffmpeg_args(VIDEO, "abc.live-video.net", KEY), popen = popen, log = logs.append)
    return b, procs

# 시작하면 프레임을 ffmpeg에 쓰고, 멈추면 남은 프레임까지 쓴 뒤 입력을 닫음. 로그에 키 없음
def test_broadcaster_push_and_stop():
    logs = []
    b, procs = make(logs)
    frame = np.zeros((720, 1280, 3), np.uint8)
    assert b.push(frame) is False                                         # 시작 전에는 받지 않음
    b.start()
    assert b.alive() and procs[0].args[-1].endswith(KEY)
    assert all(b.push(frame) for _ in range(3))
    b.stop()
    assert procs[0].stdin.data == [1280 * 720 * 3] * 3 and procs[0].stdin.closed
    assert not b.alive() and b.push(frame) is False
    assert KEY not in " ".join(logs)

# 720p가 아닌 프레임은 크기를 맞춰 넘김
def test_broadcaster_resizes():
    b, procs = make([])
    b.start()
    b.push(np.zeros((1080, 1920, 3), np.uint8))
    b.stop()
    assert procs[0].stdin.data == [1280 * 720 * 3]

# ensure: 켜야 하면 시작, ffmpeg가 죽었으면 다시 시작, 꺼야 하면 멈춤
def test_ensure():
    logs = []
    b, procs = make(logs)
    b.ensure(True)
    b.ensure(True)
    assert len(procs) == 1                                                # 이미 돌고 있으면 그대로
    procs[0].dead = True                                                  # ffmpeg가 죽음
    b.ensure(True)
    assert len(procs) == 2 and b.alive() and any("다시 시작" in l for l in logs)
    b.ensure(False)
    assert not b.alive() and procs[1].stdin.closed
    b.ensure(False)                                                       # 꺼져 있으면 아무것도 안 함
    assert len(procs) == 2

# 측정용: 같은 인코딩을 하고 출력은 버림
def test_null_args():
    args = null_args(VIDEO)
    assert args[-3:] == ["-f", "null", "-"]
    assert "libx264" in args
    assert not any("rtmps" in s for s in args)

