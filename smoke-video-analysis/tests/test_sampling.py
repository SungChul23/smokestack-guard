import importlib.util
import random
import pytest
from pathlib import Path

# scripts는 패키지가 아니여서 파일 경로로 불러옴
spec = importlib.util.spec_from_file_location("sample_dfire", Path(__file__).resolve().parents[1] / "scripts" / "sample_dfire.py")
sd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sd)

# 구간별 박스 크기 (정규화 폭 = 높이)
SIZE = {"small": 0.05, "medium": 0.2, "large": 0.5}

@pytest.fixture
def fake_dfire(tmp_path):
    '''
        구간마다 60장, 그 중 10장은 불꽃 동반, 10장은 연기 박스 2개, 연기 없는 이미지와 불꽃만 있는 이미지도 섞음
    '''
    for split in ("train", "test"):
        (tmp_path / split / "images").mkdir(parents = True)
        (tmp_path / split / "labels").mkdir(parents = True)
    k = 0
    for name, s in SIZE.items():
        for i in range(60):
            lines = [f"0 0.5 0.5 {s} {s}"]
            if i < 10:
                lines.append("1 0.2 0.2 0.1 0.1")           # 불꽃 동반
            elif i < 20:
                lines.append(f"0 0.3 0.3 {s / 2} {s / 2}")  # 연기 박스가 2개

            split = "train" if k % 2 else "test"
            (tmp_path / split / "labels" / f"{name}_{i}.txt").write_text("\n".join(lines) + "\n", encoding = "utf-8")
            (tmp_path / split / "images" / f"{name}_{i}.jpg").write_bytes(b"")
            k += 1

    (tmp_path / "train" / "labels" / "empty.txt").write_text("", encoding = "utf-8")    # 연기, 불꽃 없음
    (tmp_path / "train" / "images" / "empty.jpg").write_bytes(b"")
    (tmp_path / "train" / "labels" / "fireonly.txt").write_text("1 0.5 0.5 0.2 0.2\n", encoding = "utf-8")
    (tmp_path / "train" / "images" / "fireonly.jpg").write_bytes(b"")
    return tmp_path

def picks(root, seed):
    return sd.select(sd.scan(root), random.Random(seed))

# 같은 seed면 같은 목록, 다른 seed면 다른 목록
def test_same_seed_same_list(fake_dfire):
    key = lambda rs: [(r["split"], r["stem"]) for r in rs]
    assert key(picks(fake_dfire, 0)) == key(picks(fake_dfire, 0))
    assert key(picks(fake_dfire, 0)) != key(picks(fake_dfire, 1))

# 구간별 35 / 35 / 30 장, 중복 없음
def test_quota_per_bin(fake_dfire):
    rs = picks(fake_dfire, 0)
    assert len(rs) == 100 and len({(r["split"], r["stem"]) for r in rs}) == 100
    assert {b: sum(r["bin"] == b for r in rs) for b in SIZE} == {"small": 35, "medium": 35, "large": 30}

# 모든 샘플에 연기 박스가 있고, 연기 없는 이미지, 불꽃만 있는 이미지는 후보에서 빠짐
def test_only_smoke_images(fake_dfire):
    stems = {r["stem"] for r in sd.scan(fake_dfire)}
    assert "empty" not in stems and "fireonly" not in stems
    assert all(r["n_smoke"] >= 1 for r in picks(fake_dfire, 0))

# 구간마다 불꽃 동반 5장, 박스 2개 이상 5장 이상
def test_special_cases_per_bin(fake_dfire):
    rs = picks(fake_dfire, 0)
    for b in SIZE:
        in_bin = [r for r in rs if r["bin"] == b]
        assert sum(r["has_fire"] for r in in_bin) >= 5
        assert sum(r["n_smoke"] >= 2 for r in in_bin) >= 5