import sys
from pathlib import Path
import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from train_unet import SmokeDataset, read_paths

def make_images(root, names):
    # root/images/train 아래 작은 이미지, 첫 장에만 라벨(사각형 폴리곤)
    img_dir = root / "images" / "train"
    lab_dir = root / "labels" / "train"
    img_dir.mkdir(parents = True)
    lab_dir.mkdir(parents = True)
    for n in names:
        cv2.imwrite(str(img_dir / n), np.full((36, 64, 3), 100, dtype = np.uint8))
    (lab_dir / (Path(names[0]).stem + ".txt")).write_text("0 0.1 0.1 0.5 0.1 0.5 0.5 0.1 0.5\n", encoding = "utf-8")
    return img_dir

def test_read_paths_dir_and_list(tmp_path):
    img_dir = make_images(tmp_path, ["b.jpg", "a.png"])
    (img_dir / "note.txt").write_text("x", encoding = "utf-8")        # 이미지가 아닌 파일은 빠짐
    paths = read_paths(img_dir)
    assert [Path(p).name for p in paths] == ["a.png", "b.jpg"]        # 이름 순서
    lst = tmp_path / "list.txt"
    lst.write_text("\n".join(paths) + "\n", encoding = "utf-8")
    assert read_paths(lst) == paths                                    # 목록 파일이면 그 안의 경로

def test_no_cache_same_as_cache_and_limit(tmp_path):
    img_dir = make_images(tmp_path, ["a.jpg", "b.jpg", "c.jpg"])
    on = SmokeDataset(img_dir, False, cache = True)
    off = SmokeDataset(img_dir, False, cache = False)
    assert off.cache is None and len(off) == 3
    for i in range(3):
        x1, y1 = on[i]
        x2, y2 = off[i]
        assert (x1 == x2).all() and (y1 == y2).all()                   # 메모리에 올리든 안 올리든 같은 입력
    assert on[0][1].sum() > 0 and on[1][1].sum() == 0                  # 라벨 있는 장만 마스크
    assert len(SmokeDataset(img_dir, False, cache = False, limit = 2)) == 2