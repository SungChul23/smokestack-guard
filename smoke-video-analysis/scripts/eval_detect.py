'''
- 학습된 Detection 모델을 IJmond로 채점.
'''
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.detect_eval import at_conf, f1, judge, summarize

def parse_args():
    ap = argparse.ArgumentParser(description = "IJmond 평가")
    ap.add_argument("--weights", default = "runs/detect_v2_100ep/weights/best.pt", help = "평가할 가중치")
    ap.add_argument("--data-dir", default = "data/ijmond_detect_eval", help = "prepare_ijmond_eval.py가 만든 폴더")
    ap.add_argument("--groups", nargs = "+", default = ["all", "kooks_2", "heldout"], help = "평가할 묶음")
    ap.add_argument("--imgsz", nargs = "+", type = int, default = [640, 1280], help = "입력 크기들")
    ap.add_argument("--conf-op", type = float, default = 0.383, help = "운영 임계값(D-Fire F1 최대 지점). P/R/F1은 이 값에서 읽음")
    ap.add_argument("--device", default = "0", help = "GPU 번호 또는 cpu")
    ap.add_argument("--out", default = "results/ijmond_eval.csv", help = "결과 표 저장 경로")
    ap.add_argument("--bg-list", default = "lists/bg_dfire_test.txt", help = "오경보 측정용 연기 없는 이미지목록. 없으면 측정 x")
    ap.add_argument("--predict", default = None, help = "이 묶음의 예측 이미지/라벨도 저장 (오탐·미탐 눈으로 확인용)")
    ap.add_argument("--predict-conf", type = float, default = 0.1, help = "예측 저장에 쓸 임계값")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def read_labels(path):
    '''
        YOLO 라벨 파일을 박스 목록으로 읽음
    '''
    if not path.exists():
        return []
    return [tuple(map(float, l.split()[1:5])) for l in path.read_text(encoding = "utf-8").splitlines() if l.strip()]

def score(model, data_yaml, list_file, imgsz, conf_op, device):
    '''
        1) conf = 0.001로 채점해 mAP를 구하고, 운영 임계값의 P/R은 곡선에서 읽음
        2) 운영 임계값으로 예측을 한 번 더 해서 IoU 0.3/0.5 지표와 이미지 단위 지표를 직접 계산
    '''
    m = model.val(data = str(data_yaml), imgsz = imgsz, conf = 0.001, device = device,
                  plots = False, verbose = False, save_json = False).box
    p = at_conf(m.p_curve[0], conf_op)
    r = at_conf(m.r_curve[0], conf_op)
    out = {"map50": float(m.map50), "map50_95": float(m.map), "precision": p, "recall": r, "f1": f1(p, r)}

    items = []
    for res in model.predict(source = str(list_file), imgsz = imgsz, conf = conf_op, device = device, stream = True, verbose = False):
        img = Path(res.path)
        lab = img.parents[2] / "labels" / img.parent.name / (img.stem + ".txt")
        preds = [tuple(b) for b in res.boxes.xywhn.tolist()]
        items.append((read_labels(lab), preds))
    out.update(summarize(items))
    return out

def false_alarm(model, list_file, imgsz, conf_op, device):
    '''
        연기 없는 이미지에서 박스가 하나라도 나온 비율
    '''
    items = [([], [tuple(b) for b in r.boxes.xywhn.tolist()]) 
             for r in model.predict(source = str(list_file), imgsz = imgsz, conf = conf_op, 
                                    device = device, stream = True, verbose = False)
    ]
    s = summarize(items)
    return s["img_false_alarm"], s["n_bg_img"]

def main():
    a = parse_args()
    weights, data_dir = resolve(a.weights), resolve(a.data_dir)
    if not weights.exists():
        sys.exit(f"[중단] 가중치가 없다: {weights}")
    yamls = {g: data_dir / f"data_{g}.yaml" for g in a.groups}
    absent = [str(y) for y in yamls.values() if not y.exists()]
    if absent:
        sys.exit(f"[중단] data yaml이 없다: {absent[0]}\n먼저 scripts/perpare_ijmond_eval.py를 실행")

    from ultralytics import YOLO
    model = YOLO(str(weights))
    bg = data_dir / a.bg_list
    bg_fa = {}
    if bg.exists():
        for sz in a.imgsz:
            bg_fa[sz] = false_alarm(model, bg, sz, a.conf_op, a.device)
            print(f"오경보 imgsz = {sz}: {bg_fa[sz][0]:.4f} ({round(bg_fa[sz][0] * bg_fa[sz][1])}/{bg_fa[sz][1]}장)")
    else:
        print(f"[알림] {bg}가 없어 오경보는 측정하지 않는다 (scripts/make_bg_list.py로 만든다)")
    rows = []
    for g, y in yamls.items():
        for sz in a.imgsz:
            lst = data_dir / "lists" / f"{g}.txt"
            s = score(model, y, lst, sz, a.conf_op, a.device)
            n = s["n_smoke_img"] + s["n_bg_img"]
            rows.append({"group": g, "images": n, "imgsz": sz, "conf_op": a.conf_op, **s,
                         "bg_false_alarm": bg_fa.get(sz, (None, 0))[0], "n_bg_eval": bg_fa.get(sz, (None, 0))[1],
                         "verdict": judge(s["map50"])})
            print(f"{g:14s} n = {n:4d} imgsz = {sz:4d} mAP50 = {s['map50']:.3f} mAP50-95 = {s['map50_95']:.3f}  "
                  f"p = {s['precision']:.3f} R = {s['recall']:.3f} F1 = {s['f1']:.3f} -> {rows[-1]['verdict']}"
                  )
            fa = "없음" if s["img_false_alarm"] is None else f"{s['img_false_alarm']:.3f}"
            print(f"{'':14s} IoU0.3 R={s['recall_iou30']:.3f} P={s['precision_iou30']:.3f} | IoU0.5 R={s['recall_iou50']:.3f} P={s['precision_iou50']:.3f} | "
                  f"이미지 재현율={s['img_recall']:.3f} ({s['n_smoke_img']}장) 오경보율={fa} ({s['n_bg_img']}장)")

    out = resolve(a.out)
    out.parent.mkdir(parents = True, exist_ok = True)
    with open(out, "w", newline = "", encoding = "utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames = list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("저장: ", out)

    if a.predict:
        src = data_dir / "lists" / f"{a.predict}.txt"
        model.predict(source = str(src), imgsz = max(a.imgsz), conf = a.predict_conf, device = a.device, save = True,
                      save_txt = True, save_conf = True, project = str(out.parent), name = f"pred_{a.predict}", exist_ok = True)
        print("예측 저장: ", out.parent / f"pred_{a.predict}")

if __name__ == "__main__":
    main()