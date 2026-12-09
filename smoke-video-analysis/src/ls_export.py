'''
- Label Studio 내보내기를 YOLO 상자 라벨로 바꾸는 함수
'''
import re

UPLOAD_PREFIX = re.compile(r"^[0-9a-f]{8}-")

# 업로드할 때 붙은 접두어를 빼고 selection.csv의 파일 이름으로 되돌림
def task_file(task):
    return UPLOAD_PREFIX.sub("", task["data"]["image"].rsplit("/", 1)[-1])

# 취소되지 않은 결과 중 가장 나중에 저장한 것
def latest_annotation(task):
    anns = [a for a in task["annotations"] if not a.get("was_cancelled")]
    return max(anns, key = lambda a: a["updated_at"]) if anns else None

# 왼쪽 위 기준 % 좌표
def rect_to_yolo(v):
    x1 = min(max(v["x"] / 100, 0.0), 1.0)
    y1 = min(max(v["y"] / 100, 0.0), 1.0)
    x2 = min(max((v["x"] + v["width"]) / 100, 0.0), 1.0)
    y2 = min(max((v["y"] + v["height"]) / 100, 0.0), 1.0)
    return (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1

# 제외 표시 > 상자 있음 (양성) ? 상자 없음 (음성) 순서로 판정
def task_status(result):
    if any(r["type"] == "choices" and "exclude" in r["value"].get("choices", []) for r in result):
        return "exclude"
    return "pos" if any(r["type"] == "rectanglelabels" for r in result) else "neg"