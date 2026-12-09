'''
- 기록을 S3에 올리고, 실패하면 로컬 대기열에 S3 경로 그대로 보관했다가 다시 올림
- 같은 경로는 덮어쓰기라 여러 번 올려도 팡리 하나
- 대기열에는 경로마다 가장 새 내용 하나만 둠
'''
import json
import os
from pathlib import Path

from src.live_records import dumps_line, series_key

SPOOL_EXT = ".spool"

class Uploader:
    def __init__(self, put, spool_dir, now, prefix = "", max_age_hours = 24):
        '''
            put: 실패하면 예외, now: epoch 초, prefix: 버킷 안 접두어
        '''
        self.put, self.now, self.prefix = put, now, prefix
        self.max_age = max_age_hours * 3600
        self.dir = Path(spool_dir)
        self.dir.mkdir(parents = True, exist_ok = True)
        self.seq = 0
        self.index = {}
        for f in self._files():
            key = self._read(f)[0]["key"]
            if key in self.index:
                self.index[key].unlink(missing_ok = True)
            self.index[key] = f

    def put_json(self, key, obj):
        return self.put_bytes(key, dumps_line(obj).encode("utf-8"), "application/json")

    def put_bytes(self, key, data, content_type):
        '''
            올리면 True, 실패하면 대기열에 넣고 False
        '''
        try:
            self.put(self.prefix + key, data, content_type)
        except Exception:
            self._spool(key, data, content_type)
            return False
        self._drop(key)
        return True

    def flush_spool(self):
        '''
            대기열을 오래된 것부터 올림. 하나라도 실패하면 멈춤. 올린 수를 돌려줌
        '''
        sent = 0
        for f in self._files():
            meta, data = self._read(f)
            if "/series/" in meta["key"] and self.now() - meta["t"] > self.max_age:
                self._drop(meta["key"])
                continue
            try:
                self.put(self.prefix + meta["key"], data, meta["content_type"])
            except Exception:
                break
            self._drop(meta["key"])
            sent += 1
        return sent

    def pending(self):
        '''
            대기열에 남은 S3 경로
        '''
        return [self._read(f)[0]["key"] for f in self._files()]

# ---------- 대기열 파일: 첫 줄 = {"key", "content_type", "t"}, 그 외 = 본문 .... -----------

    def _files(self):
        return sorted(self.dir.glob("*" + SPOOL_EXT))

    def _spool(self, key, data, content_type):
        t = self.now()
        self.seq += 1
        f = self.dir / f"{int(t * 1000):013d}_{os.getpid()}_{self.seq:06d}{SPOOL_EXT}"
        tmp = f.with_suffix(".tmp")
        meta = json.dumps({"key": key, "content_type": content_type, "t": t}).encode("utf-8")
        tmp.write_bytes(meta + b"\n" + data)
        os.replace(tmp, f)
        self._drop(key)
        self.index[key] = f

    def _drop(self, key):
        f = self.index.pop(key, None)
        if f is not None:
            f.unlink(missing_ok = True)

    @staticmethod
    def _read(f):
        head, _, data = f.read_bytes().partition(b"\n")
        return json.loads(head), data

class SeriesBuffer:
    '''
        분 단위 시계열 파일: 그 분의 줄을 모아 두고, take()마다 바뀐 분 파일 전체를 돌려줌
        분이 바뀌면 새 파일ㄹ 넘어감
    '''
    def __init__(self, run_id, max_lines = 120):
        self.run_id, self.max_lines = run_id, max_lines
        self.files = {}
        self.dirty = set()

    def add(self, t, line):
        '''
            t: 그 줄의 원본 시각. 넣으면 True, 그 분 파일이 가득 차면 False
        '''
        key = series_key(self.run_id, t)
        lines = self.files.setdefault(key, [])
        if len(lines) >= self.max_lines:
            return False
        lines.append(dumps_line(line))
        self.dirty.add(key)
        return True

    def take(self):
        '''
            바뀐 분 파일 [(key, 본문)]. 지난 분은 마지막으로 한 번 돌려주고 메모리에서 뺌
        '''
        out = [(k, ("\n".join(v) + "\n").encode("utf-8")) for k, v in self.files.items() if k in self.dirty]
        self.dirty.clear()
        latest = max(self.files) if self.files else None
        self.files = {k: v for k, v in self.files.items() if k == latest}
        return out

def make_s3_put(profile, bucket):
    '''
        실제 s3 put. 키는 프로필에만 있음
    '''
    import boto3
    s3 = boto3.Session(profile_name = profile).client("s3")

    def put(key, body, content_type):
        s3.put_object(Bucket = bucket, Key = key, Body = body, ContentType = content_type)
    return put
    