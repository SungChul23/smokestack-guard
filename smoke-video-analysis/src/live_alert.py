'''
- 실시간 연기 경고 판정 
- 화면용 이벤트보다 엄격한 기준으로, 의미 있는 연기만 경고로 고름
- 프레임마다 이벤트 번호, 시각, 면적, 신뢰도를 받아 판정, 시각, 업로드, 모델과 무관한 순수 로직
'''

EPS = 1e-6

class AlertGate:
    '''
        이벤트마다 시작 시각, 최대 면적, 최고 신뢰도를 기억하다가
        지속 >= min_duration_s 이고 최대 면적 >= min_max_area_pct 인 첫 프레임에서 한 번 판정
    '''
    def __init__(self, min_duration_s, min_max_area_pct, cooldown_min = 0):
        self.min_duration_s = float(min_duration_s)
        self.min_max_area_pct = float(min_max_area_pct)
        self.cooldown_s = float(cooldown_min) * 60
        self.events = {}
        self.last_sent = None
        self.suppressed = 0

    def start(self, n, t_start, area, conf):
        '''
            이벤트 확정 때 한 번. t_start는 이벤트 시작 시각, area-conf는 확정 순간 값
        '''
        self.events[n] = {"start": t_start, "max_area": area or 0.0, "conf_max": conf or 0.0, "done": False}

    def update(self, n, t, area, conf):
        '''
            분석한 프레임 하나. 이번 프레임에서 경고 조건을 처음 넘으면 판정 정보 dict, 아니면 None  
        '''
        ev = self.events.get(n)
        if ev is None or ev["done"]:
            return None
        if area is not None:
            ev["max_area"] = max(ev["max_area"], area)
        if conf is not None:
            ev["conf_max"] = max(ev["conf_max"], conf)
        duration = t - ev["start"]
        if duration + EPS < self.min_duration_s or ev["max_area"] + EPS < self.min_max_area_pct:
            return None
        if not area:
            return None
        ev["done"] = True
        if self.last_sent is not None and t - self.last_sent + EPS < self.cooldown_s:
            self.suppressed += 1
            return None
        suppressed, self.suppressed = self.suppressed, 0
        self.last_sent = t
        return {"start": ev["start"], "t": t, "duration": duration,
                "max_area": ev["max_area"], "conf_max": ev["conf_max"], "suppressed": suppressed}
    
    def end(self, n):
        '''
            이벤트 종료 떄. 모르는 번호여도 오류 없음
        '''
        self.events.pop(n, None)