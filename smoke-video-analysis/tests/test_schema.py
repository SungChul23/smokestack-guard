import re
from pathlib import Path
from src.schema import CSV_COLUMNS

# 계약 문서 경로 생성
CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "specs" / "b-collection" / "104-smoke-video-sam2"
    / "contracts" / "experiment-artifacts.md"
)

# 계약 문서에서 CSV 이름: [열 이름들]을 뽑아내는 도우미
def contract_columns():
    text = CONTRACT.read_text(encoding = "utf-8")                               # 계약 문서를 통째로 읽음
    found = re.findall(r"### `(\w+)\.csv`\s*\n`([^`]+)`", text)           # "### `이름.csv`" 다음 줄의 `열1, 열2 ...`를 모두 찾음
    return {name: [c.strip() for c in cols.split(",")] for name, cols in found}      # 쉼표로 나누고 공백을 정리해 딕셔너리로 

# 계약 문서에 CSV 5개가 있는지 확인
def test_contract_file_has_five_csvs():
    assert set(contract_columns()) == {
        "sample_list", "masks_info", "review", "iou_ijmond", "experiments"
    }

# 코드와 문서의 CSV 이름 목록이 같은지
def test_code_and_contract_have_same_csv_names():
    assert set(CSV_COLUMNS) == set(contract_columns())               

# 열 이름과 순서까지 완전히 같은지
def test_columns_match_contract_including_order():
    expected = contract_columns()   
    for name, cols in CSV_COLUMNS.items():
        assert cols == expected[name], name                                          # 실패하면 어느 CSV인지 이름 확인 가능

# 같은 열 이름이 두 번 들어가지 않았는지
def test_no_duplicate_columns():
    for name, cols in CSV_COLUMNS.items():
        assert len(cols) == len(set(cols)), name