from src.labels import read_label

# 테스트용 임시 라벨 파일을 만드는 도우미
def write(tmp_path, text):
    p = tmp_path / "a.txt"                                                  # pytest가 테스트마다 주는 임시 폴더
    p.write_text(text, encoding = "utf-8")                                       # 주어진 내용을 파일로 저장
    return p                                                                     # 만든 파일 경로 반환

# 라벨 한 줄이 숫자 튜플로 바뀌는지 확인
def test_single_line(tmp_path):                                         
    p = write(tmp_path, "0 0.5 0.4 0.2 0.3\n")                              
    assert read_label(p) == [(0, 0.5, 0.4, 0.2, 0.3)]                            # 클래스는 정수, 나머지 넷은 실수

# 여러 박스 + 클래스 구분
def test_multiple_lines_keep_order_and_classes(tmp_path):
    p = write(tmp_path, "0 0.5 0.4 0.2 0.3\n1 0.1 0.2 0.05 0.06\n")         
    boxes = read_label(p)
    assert len(boxes) == 2                                                       # 줄 수만큼 나오는지
    assert [b[0] for b in boxes] == [0, 1]                                       # 순서와 클래스가 유지 되는지

# 빈 파일 처리
def test_empty_file(tmp_path):
    assert read_label(write(tmp_path, "")) == []                                 # 에러 없이 빈 목록

# 깨진 줄 방어
def test_blank_and_malformed_lines_are_skipped(tmp_path):
    text = "\n0 0.5 0.4 0.2 0.3\n0 0.5 0.4\n    \n1 0.1 0.2 0.05 0.06 0.9\n"     # 빈 줄, 정상 줄, 값이 3개뿐인 줄, 공백만 있는 줄, 값이 6개인 줄
    assert read_label(write(tmp_path, text)) == [(0, 0.5, 0.4, 0.2, 0.3)]        # 정상 한 줄만 남음

# 윈도우식 줄바꿈 확인 (\r\n)
def test_crlf_line_endings(tmp_path):
    p = write(tmp_path, "0 0.5 0.4 0.2 0.3\r\n1 0.1 0.2 0.05 0.06\r\n")
    assert len(read_label(p)) == 2 