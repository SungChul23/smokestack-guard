'''
- 실시간 stream에서 프레임을 받는 부분
    - read_loop: 별도 스레드에서 stream을 계속 읽어 "가장 최신 프레임 하나"만 보관. 끊기면 다시 연결
    - sample_latest: 1/fps마다 최신 프레임을 꺼내 (시각, 프레임)으로 내보냄. 오래 새 프레임이 없으면 (시각, None)으로 끊김 알림
    - stream은 초당 25~30장이 계속 들어옴
    - 들어오는대로 쌓으면 분석이 점점 밀려 딜레이 발생 가능
'''
import threading

class LatestFrame:
    '''
        읽는 스레드가 넣고 분석 쪽이 꺼내는 '가장 최신 프레임 한 장' 보관함
    '''
    def __init__(self):
        self._lock = threading.Lock()
        self._seq, self._stamp, self._frame = 0, None, None

    def put(self, frame, stamp):
        with self._lock:
            self._seq += 1
            self._stamp, self._frame = stamp, frame

    def get_new(self, last_seq):
        '''
            last_seq 이후 새 프레임이 있으면 (번호, 시각, 프레임), 없으면 None
        '''
        with self._lock:
            if self._seq > last_seq:
                return self._seq, self._stamp, self._frame
            return None

def read_loop(open_cap, latest, stop, now, sleep, retry = 2.0, replay_fps = None, on_frame = None):
    '''
        stream을 읽어 latest에 계속 넣음. 연결이 끊기거나 실패하면 retry초 뒤 다시 연결
        open_cap: () -> cv2.VideoCapture 같은 객체 (isOpened, read, release)
        replay_fps: 파일을 실시간 속도로 흉내 낼 때 원본 fps. stream이면 None
        on_frame(frame, t): 모든 프레임마다 부름. 분석은 latest에서 골라 씀
    '''
    last_t = None                                                   # 마지막으로 넣은 프레임 시각
    while not stop():                                               # 멈추라는 신호가 올 때까지
        cap = open_cap()                                       # 연결 열기
        if cap is None or not cap.isOpened():                       # 못 열었다면
            sleep(retry)                                            # retry초 쉬고 
            continue                                                # 다시 시도
        stamp = getattr(cap, "stamp", None)             # 원본 시각 계산 함수
        refresh_t = getattr(cap, "refresh_t", None)     # 새 주소로 바꿀 시각
        refreshing = False                                          # 갱신 때문에 닫는지
        while not stop():                                           # 이 연결로 계속 읽기
            if refresh_t is not None and now() >= refresh_t:        # 주소 만료 30분 전이 되면
                refreshing = True                                   # 기다리지 않고 바로 다시 엶
                break                                   
            ok, frame = cap.read()                        # 프레임 한 장 읽기            
            if not ok:                                              # 끊기면
                break                                               # 이 연결을 닫고 다시 연결
            t_recv = now()                                     # 받은 시각
            t = stamp(t_recv) if stamp else t_recv       # 원본 시각 또는 받은 시각
            if stamp and last_t is not None and t <= last_t:        # 새 연결이 이미 본 구간부터 다시 줄 때
                continue                                            # 건너뜀
            last_t = t                                   # 마지막 시각 갱신
            latest.put(frame, t)                                    # 분석 쪽이 꺼내 갈 최신 프레임
            if on_frame:                                            
                on_frame(frame, t)                                  # 모든 프레임을 그리기, 송출 쪽에 넘김
            if replay_fps:                                          # 파일을 실시간처럼 재생할 때만
                sleep(1 / replay_fps)                               # 한 프레임 시간만큼 쉼

        cap.release()                                               # 연결 닫기
        if not stop() and not refreshing:                           # 끊겼을 때만 retry초 쉼
            sleep(retry)

def sample_latest(latest, fps, now, sleep, stop, max_wait = 10.0):
    '''
        1 / fps마다 최신 프레임 하나를 (찍힌 시각, 프레임)으로 내보냄. 같은 프레임은 두 번 내보내지 않음
        새 프레임이 max_wait초 넘게 없으면 (현재 시각, none)을 한 번 내보내 끊김을 알림
        끊김 시각은 프레임과 같은 시계로: 마지막 프레임 시각 + 그 뒤 지난 시간
    ''' 
    period = 1 / fps                                                            # 분석 간격
    last_seq, next_tick = 0, now()                                  # 마지막으로 꺼낸 번호, 다음 분석 시간
    last_new = now()                                                            # 마지막으로 새 프레임을 받은 작엄
    last_stamp = None                                                                # 마지막으로 내보낸 프레임 시각
    while not stop():                                                                
        got = latest.get_new(last_seq)                                          # 새 프레임이 있으면
        t = now()
        if got:
            last_seq, stamp, frame = got
            last_new, last_stamp = t, stamp                                # 받은 시각과 원본 시각 기억
            yield stamp, frame                                                       # 분석으로 내보냄  
        elif t - last_new > max_wait:                                                # 너무 오래 새 프레임이 없으면
            gap_t = t if last_stamp is None else last_stamp + (t - last_new)    # 원본 시각 기준으로 맞춤
            yield gap_t, None                                                        # 끊김 알림
            last_new = t                                                        # 다음 알림은 또 max_wait 뒤
            if last_stamp is not None:                                               
                last_stamp = gap_t                                              # 다음 끊김 알림도 이어서 계산
        next_tick = max(next_tick + period, now())                              # 밀려도 몰아서 따라잡지 않음
        sleep(max(0.0, next_tick - now()))                                           # 다음 분석 시각까지 쉼