'''
- 영상 입력이 파일 경로인지 네트워크 주소인지 구분하고, 결과 파일 이름을 정함
- 모델과 시간 처리는 "프레임"만 받으면 되므로, 입력이 파일이든 링크든 같은 분석을 쓸 수 있음
'''
from pathlib import Path
from urllib.parse import unquote, urlparse

URL_SCHEMES = ("http://", "https://", "rtsp://")

def is_url(s):
    '''
        파일 경로가 아니라 네트워크 주소인가
    '''
    return s.strip().lower().startswith(URL_SCHEMES)

def source_name(s):
    '''
        결과 파일 이름에 쓸 이름: 링크면 주소 끝의 파일 이름, 파일이면 확장자를 뺀 이름
    '''
    if is_url(s):
        path = unquote(urlparse(s.strip()).path)
        return Path(path).stem or "stream"
    return Path(s).stem

def source_label(s):
    '''
        결과 Json에 남길 입력 이름: 링크느 ?뒤를 지운 주소, 파일은 파일 이름만
    '''
    if is_url(s):
        return urlparse(s.strip())._replace(query = "", fragment = "").geturl()
    return Path(s).name