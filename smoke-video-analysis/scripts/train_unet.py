'''
- U-Net(smp, ResNet34 ImageNet) 연기 Segmentation 학습 (spec 104 메모 6절, U01)
- 데이터: S07과 같은 목록 (ft_neg300_train / ft_neg300_val), 정답은 폴리곤 라벨을 합친 이진 마스크
- best.pt는 검증 픽셀 IoU 기준으로 저장, epoch마다 진행 상황 출력
'''
import argparse
import csv
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.unet_infer import IN_H, IN_W, build_unet, to_tensor
from src.unet_seg import label_to_semantic
from src.unet_aug import yolo_augment

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def label_path(img_path):
    p = Path(img_path)
    return p.parents[2] / "labels" / p.parent.name / (p.stem + ".txt")

def read_paths(spec):
    '''
        목록 txt -> 그 안의 이미지 경로들, 폴더 -> 그 안의 jpg, png 전부
    '''
    p = Path(spec)
    if p.is_dir():
        return sorted(str(q) for q in p.iterdir() if q.suffix.lower() in (".jpg", ".jpeg", ".png"))
    return p.read_text(encoding = "utf-8").split()

def load_pair(img_path):
    '''
        이미지 경로 -> (입력 크기 BGR 이미지, 같은 크기 0/1 마스크)
    '''
    img = cv2.resize(cv2.imread(img_path), (IN_W, IN_H), interpolation = cv2.INTER_AREA)
    lp = label_path(img_path)
    lines = lp.read_text(encoding = "utf-8").splitlines() if lp.exists() else []
    return img, label_to_semantic(lines, w = IN_W, h = IN_H)

class SmokeDataset(torch.utils.data.Dataset):
    def __init__(self, list_path, train, aug = "basic", cache = True, limit = 0):
        self.paths = read_paths(list_path)
        if limit:
            self.paths = self.paths[:limit]                 # 시험 작업용: 앞에서 limit장만
        self.train = train
        self.aug = aug                                      # basic: U01·U01b, yolo: S07과 같은 증강 (U01c)
        self.mosaic = True                                  # 학습 루프가 epoch마다 켜고 끔 (마지막 10 epoch 끔)
        # cache: 미리 줄여 메모리에 (IJmond 학습+검증 약 0.8GB). D-Fire 1.6만 장은 메모리에 안 들어가 그때그때 읽음
        self.cache = [load_pair(p) for p in self.paths] if cache else None

    def __len__(self):
        return len(self.paths)

    def get(self, i):
        # 메모리에 있으면 꺼내고, 없으면 디스크에서 읽어 줄임
        return self.cache[i] if self.cache is not None else load_pair(self.paths[i])

    def __getitem__(self, i):
        img, mask = self.get(i)
        if self.train and self.aug == "yolo":
            # mosaic이면 이 이미지 + 무작위 3장
            items = [(img, mask)]
            if self.mosaic:
                items += [self.get(j) for j in random.choices(range(len(self.paths)), k = 3)]
            img, mask = yolo_augment(items, IN_W, IN_H, random, self.mosaic)
        elif self.train:
            if random.random() < 0.5:                                   # 좌우 뒤집기
                img, mask = img[:, ::-1], mask[:, ::-1]
            a = random.uniform(0.8, 1.2)                                # 대비 ±20%
            b = random.uniform(-0.2, 0.2) * 255                         # 밝기 ±20%
            img = np.clip(img.astype(np.float32) * a + b, 0, 255).astype(np.uint8)
        x = to_tensor(np.ascontiguousarray(img))
        y = torch.from_numpy(np.ascontiguousarray(mask)).float()[None]
        return x, y

def dice_loss(logits, target, eps = 1.0):
    '''
        이미지마다 Dice 손실의 평균. 연기 없는 이미지에서 무엇이든 칠하면 손실이 커짐
    '''
    p = torch.sigmoid(logits)
    inter = (p * target).sum((1, 2, 3))
    return (1 - (2 * inter + eps) / (p.sum((1, 2, 3)) + target.sum((1, 2, 3)) + eps)).mean()

@torch.no_grad()
def pixel_iou(model, loader, dev):
    '''
        검증 셋 전체 픽셀 IoU (확률 0.5 기준 = logit 0)
    '''
    model.eval()
    inter, union = 0, 0
    for x, y in loader:
        with torch.autocast("cuda", dtype = torch.float16):
            p = model(x.to(dev)) > 0
        y = y.to(dev) > 0.5
        inter += (p & y).sum().item()
        union += (p | y).sum().item()
    return inter / max(union, 1)

def main():
    ap = argparse.ArgumentParser(description = "U-Net 연기 Segmentation 학습 (U01)")
    ap.add_argument("--train", default = "data/ijmond_seg_yolo/lists/ft_neg300_train.txt")
    ap.add_argument("--val", default = "data/ijmond_seg_yolo/lists/ft_neg300_val.txt")
    ap.add_argument("--out", default = "runs/unet_u01")
    ap.add_argument("--epochs", type = int, default = 100)
    ap.add_argument("--patience", type = int, default = 20)
    ap.add_argument("--batch", type = int, default = 8)
    ap.add_argument("--lr", type = float, default = 3e-4)
    ap.add_argument("--seed", type = int, default = 0)
    ap.add_argument("--aug", default = "basic", choices = ["basic", "yolo"], help = "yolo: S07과 같은 증강 (U01c)")
    ap.add_argument("--close-mosaic", type = int, default = 10, help = "마지막 몇 epoch는 mosaic 끔 (S07과 같음)")
    ap.add_argument("--init", default = None, help = "이 가중치에서 시작 (U02: D-Fire 사전 학습 best.pt)")
    ap.add_argument("--no-cache", action = "store_true", help = "이미지를 메모리에 올리지 않고 그때그때 읽음 (D-Fire 사전 학습)")
    ap.add_argument("--workers", type = int, default = 0, help = "이미지 읽기 프로세스 수 (SageMaker 4, 로컬 0)")
    ap.add_argument("--limit", type = int, default = 0, help = "시험용: 학습·검증 앞에서 이만큼만 (0이면 전부)")
    a = ap.parse_args()

    random.seed(a.seed)
    np.random.seed(a.seed)
    torch.manual_seed(a.seed)
    dev = "cuda"

    print("데이터 읽는 중...")
    cache = not a.no_cache
    # persistent_workers는 쓰지 않음: 켜면 epoch마다 바꾸는 mosaic 값이 작업 프로세스에 전달되지 않음
    tr = torch.utils.data.DataLoader(SmokeDataset(resolve(a.train), True, aug = a.aug, cache = cache, limit = a.limit),
                                     batch_size = a.batch, shuffle = True, drop_last = True, num_workers = a.workers)
    va = torch.utils.data.DataLoader(SmokeDataset(resolve(a.val), False, cache = cache, limit = a.limit),
                                     batch_size = a.batch, num_workers = a.workers)

    model = build_unet(encoder_weights = "imagenet").to(dev)
    if a.init:
        model.load_state_dict(torch.load(resolve(a.init), map_location = dev)["state_dict"])    # 사전 학습 가중치에서 시작 (U02)
        print("시작 가중치:", a.init)
    opt = torch.optim.AdamW(model.parameters(), lr = a.lr, weight_decay = 1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max = a.epochs)
    scaler = torch.amp.GradScaler()
    bce = torch.nn.BCEWithLogitsLoss()

    out = resolve(a.out)
    (out / "weights").mkdir(parents = True, exist_ok = True)
    log = open(out / "results.csv", "w", newline = "", encoding = "utf-8")
    writer = csv.writer(log)
    writer.writerow(["epoch", "loss", "val_iou", "lr", "sec"])

    best, best_ep = -1.0, 0
    for ep in range(1, a.epochs + 1):
        tr.dataset.mosaic = ep <= a.epochs - a.close_mosaic        # 마지막 10 epoch는 mosaic 끔
        if ep == a.epochs - a.close_mosaic + 1 and a.aug == "yolo":
            print("mosaic 끔 (마지막 epoch들)")
        model.train()
        t0, losses = time.time(), []
        for x, y in tr:
            x, y = x.to(dev), y.to(dev)
            with torch.autocast("cuda", dtype = torch.float16):
                logits = model(x)
            logits = logits.float()
            loss = bce(logits, y) + dice_loss(logits, y)
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            losses.append(loss.item())
        lr = opt.param_groups[0]["lr"]
        sched.step()

        iou = pixel_iou(model, va, dev)
        sec = time.time() - t0
        writer.writerow([ep, f"{np.mean(losses):.4f}", f"{iou:.4f}", f"{lr:.2e}", f"{sec:.0f}"])
        log.flush()
        ck = {"state_dict": model.state_dict(), "encoder": "resnet34", "in_w": IN_W, "in_h": IN_H, "epoch": ep}
        torch.save(ck, out / "weights" / "last.pt")
        mark = ""
        if iou > best:
            best, best_ep = iou, ep
            torch.save(ck, out / "weights" / "best.pt")
            mark = " *best"
        print(f"epoch {ep:3d}/{a.epochs}  loss {np.mean(losses):.4f}  val IoU {iou:.4f}  {sec:.0f}초{mark}")
        if ep - best_ep >= a.patience:
            print(f"조기 종료: {a.patience} epoch 동안 개선 없음")
            break

    log.close()
    print(f"best epoch {best_ep}, val IoU {best:.4f} -> {out / 'weights' / 'best.pt'}")

if __name__ == "__main__":
    main()