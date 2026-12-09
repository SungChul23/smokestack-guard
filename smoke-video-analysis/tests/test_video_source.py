from src.video_source import is_url, source_label, source_name

# http, https, rtsp로 시작하면 링크로 봄
def test_is_url():
    assert is_url("https://example.com/a.mp4")
    assert is_url("HTTP://example.com/a.mp4")
    assert is_url("rtsp://192.168.0.10/stream")
    assert not is_url("videos/a.mp4")
    assert not is_url("C:/videos/a.mp4")

# 결과 파일 이름: 링크면 주소의 파일 이름, 이름이 없으면 "stream", 파일이면 확장자 뺀 이름
def test_source_name():
    assert source_name("https://example.com/path/clip01.mp4?x=1") == "clip01"
    assert source_name("https://example.com/my%20clip.mp4") == "my clip"
    assert source_name("rtsp://192.168.0.10/") == "stream"
    assert source_name("videos/pixabay.mp4") == "pixabay"

# 결과 Json에 남길 이름: 링크의 ?뒤는 지우고, 파일은 경로 없이 이름만
def test_source_label():
    assert source_label("https://example.com/a/clip.mp4?token=SECRET#t=5") == "https://example.com/a/clip.mp4"
    assert source_label("C:/Users/someone/videos/clip.mp4") == "clip.mp4"