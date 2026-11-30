"""IJmond 마스크 겹쳐 보기 (육안 검수용).

이미지 위에 마스크를 반투명으로 겹쳐서 컨택트 시트(PNG)로 저장한다.
  - 고불투명(255): 빨강,  저불투명(155): 노랑,  윤곽선: 흰색
  - 각 타일 = [원본 | 겹침] 나란히, 하단에 파일명·카메라·마스크 면적 비율 표시

사용 예:
  python scripts/overlay_ijmond.py --root data/ijmond_seg/test --n 40
  python scripts/overlay_ijmond.py --root ... --camera kooks_1 --n 24 --seed 1
  python scripts/overlay_ijmond.py --root ... --source raw --n 16
  python scripts/overlay_ijmond.py --root ... --sort-by area --n 24   # 면적 작은/큰 순서로 확인

필요 패키지: pillow, numpy
"""
import argparse
import random
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HIGH, LOW = 255, 155
COLORS = {HIGH: (255, 40, 40), LOW: (255, 210, 0)}


def camera_of(name: str) -> str:
    m = re.match(r"(kooks_\d|hoogovens_\d_\d)", name)
    return m.group(1) if m else "unknown"


def make_overlay(img: np.ndarray, mask: np.ndarray, alpha: float) -> np.ndarray:
    out = img.astype(np.float32).copy()
    for val, color in COLORS.items():
        sel = mask == val
        if sel.any():
            out[sel] = out[sel] * (1 - alpha) + np.array(color, np.float32) * alpha
    # 윤곽선: 연기(>0) 영역의 경계 픽셀
    m = mask > 0
    edge = m & ~(
        np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1)
    )
    out[edge] = (255, 255, 255)
    return out.clip(0, 255).astype(np.uint8)


def make_tile(img_path: Path, mask_path: Path, tile: int, alpha: float):
    img = np.array(Image.open(img_path).convert("RGB"))
    mask = np.array(Image.open(mask_path))
    if mask.ndim == 3:
        mask = mask[..., 0]
    if mask.shape[:2] != img.shape[:2]:
        raise ValueError(f"크기 불일치: {img.shape[:2]} vs {mask.shape[:2]}")
    area = float((mask > 0).mean())
    low_share = float((mask == LOW).sum() / max((mask > 0).sum(), 1))
    ov = make_overlay(img, mask, alpha)

    def fit(a):
        im = Image.fromarray(a)
        im.thumbnail((tile, tile))
        canvas = Image.new("RGB", (tile, tile), (30, 30, 30))
        canvas.paste(im, ((tile - im.width) // 2, (tile - im.height) // 2))
        return canvas

    pair = Image.new("RGB", (tile * 2, tile + 34), (20, 20, 20))
    pair.paste(fit(img), (0, 0))
    pair.paste(fit(ov), (tile, 0))
    d = ImageDraw.Draw(pair)
    d.text((4, tile + 3), img_path.name[:70], fill=(220, 220, 220))
    d.text(
        (4, tile + 18),
        f"{camera_of(img_path.name)} | smoke area {area*100:.2f}% | low-opacity share {low_share*100:.0f}%",
        fill=(255, 220, 120),
    )
    return pair, area


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="IJmond 'test' 폴더 (images, masks, cropped 포함)")
    ap.add_argument("--source", choices=["cropped", "raw"], default="cropped")
    ap.add_argument("--n", type=int, default=40, help="확인할 이미지 수")
    ap.add_argument("--camera", default=None, help="카메라 필터 (kooks_1, kooks_2, hoogovens_6_7)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tile", type=int, default=420, help="타일 한 변 픽셀")
    ap.add_argument("--cols", type=int, default=2, help="시트 한 줄당 [원본|겹침] 쌍 수")
    ap.add_argument("--per-sheet", type=int, default=8, help="시트 한 장당 쌍 수")
    ap.add_argument("--alpha", type=float, default=0.45)
    ap.add_argument("--include-empty", action="store_true", help="연기 없는 이미지도 포함")
    ap.add_argument("--sort-by", choices=["random", "area"], default="random",
                    help="area: 면적 순으로 고르게 샘플링해 작은 연기~큰 연기를 모두 확인")
    ap.add_argument("--out", default="overlay_out")
    a = ap.parse_args()

    root = Path(a.root)
    base = root / "cropped" if a.source == "cropped" else root
    img_dir, mask_dir = base / "images", base / "masks"
    if not img_dir.is_dir() or not mask_dir.is_dir():
        sys.exit(f"폴더를 찾을 수 없음: {img_dir} / {mask_dir}")

    imgs = sorted(img_dir.glob("*.jpg"))
    pairs = []
    for ip in imgs:
        if a.camera and camera_of(ip.name) != a.camera:
            continue
        mp = mask_dir / (ip.stem + ".png")
        if not mp.exists():
            continue
        pairs.append((ip, mp))
    if not pairs:
        sys.exit("조건에 맞는 이미지가 없음")

    # 면적 계산 (연기 없는 마스크 제외 + 면적 순 정렬용)
    info = []
    for ip, mp in pairs:
        m = np.array(Image.open(mp))
        if m.ndim == 3:
            m = m[..., 0]
        area = float((m > 0).mean())
        if area == 0 and not a.include_empty:
            continue
        info.append((area, ip, mp))
    if not info:
        sys.exit("연기가 있는 마스크가 없음 (--include-empty 사용)")

    rng = random.Random(a.seed)
    if a.sort_by == "area":
        info.sort(key=lambda x: x[0])
        step = max(len(info) / a.n, 1)
        chosen = [info[int(i * step)] for i in range(min(a.n, len(info)))]
    else:
        chosen = rng.sample(info, min(a.n, len(info)))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    tiles, areas = [], []
    for area, ip, mp in chosen:
        try:
            t, ar = make_tile(ip, mp, a.tile, a.alpha)
        except Exception as e:  # noqa: BLE001
            print(f"[skip] {ip.name}: {e}")
            continue
        tiles.append(t)
        areas.append(ar)

    th, tw = tiles[0].height, tiles[0].width
    sheets = 0
    for s in range(0, len(tiles), a.per_sheet):
        group = tiles[s : s + a.per_sheet]
        rows = (len(group) + a.cols - 1) // a.cols
        sheet = Image.new("RGB", (tw * a.cols, th * rows), (0, 0, 0))
        for k, t in enumerate(group):
            sheet.paste(t, ((k % a.cols) * tw, (k // a.cols) * th))
        sp = out / f"overlay_{a.source}_{a.camera or 'all'}_{sheets + 1:02d}.png"
        sheet.save(sp)
        sheets += 1
        print("saved", sp)

    print(f"\n총 {len(tiles)}장 확인용 시트 {sheets}장 생성 → {out.resolve()}")
    print(f"면적 비율: 최소 {min(areas)*100:.2f}% / 중앙값 {np.median(areas)*100:.2f}% / 최대 {max(areas)*100:.2f}%")
    print("\n[육안 확인 체크리스트]")
    print(" - 옅은 연기(노랑)가 실제 연기 범위를 과하게 덮거나 놓치는가?")
    print(" - 굴뚝 구조물·구름·하늘이 마스크에 섞이는가?")
    print(" - 면적 정의: 고불투명(빨강)만 vs 합친 마스크(빨강+노랑) 중 면적 분석 목적에 맞는 쪽은?")


if __name__ == "__main__":
    main()
