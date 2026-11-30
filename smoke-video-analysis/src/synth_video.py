'''
- 합성 영상 설계: 연기 이미지 구간과 빈 구간을 이어 붙여, 정답 시각을 아는 영상으로 생성
'''
def plan_frames(segments, fps, hold):
    '''
        segments: [("gap", 초) 또는 ("smoke", 초),..] 순서대로 
        hold: 연기 이미지 한 장을 보여줄 시간 
        반환: (프레임별 ("gap", 초) 또는 ("smoke", 이미지 순번) 목록, 정답 (시각, 끝) 목록)
    '''
    per_img = max(1, round(hold * fps))
    frames, truth, k = [], [], 0
    for kind, sec in segments:
        n = round(sec * fps)
        if kind == "smoke":
            truth.append((len(frames) / fps, (len(frames) + n) / fps))
            for j in range(n):
                frames.append(("smoke", k + j // per_img))
            k += -(-n // per_img)
        elif kind == "gap":
            frames.extend([("gap", None)] * n)
        else:
            raise ValueError(f"모르는 구간: {kind}")
    return frames, truth
