"""
- 실시간 연기 분석 시연 라우트
- 계약: specs/b-collection/105-smoke-live-relay/contracts/ (기록, 송출 제어, S3 경로)
    - 작업자가 S3 기록 버킷 smoke-live/<camera>/에 쓴 파일을 회원에게 그대로 넘김 (카메라 3대)
    - GET  /cameras         카메라 목록 [{id, name}] (설정 순서)
    - 아래는 모두 camera(카메라 ID)를 받음. 목록에 없으면 404 unknown_camera
    - GET  /status          status/latest.json + paused (지금 - at > 30초, 파일 없음·틀림도 true)
                            + viewers (지금 보는 화면 수, 60초 안 시청 신호 파일 수. A #138)
    - GET  /events?limit=20 지금 run(status의 run_id)의 이벤트, 최신순 + 경보 사진 서명 URL
    - GET  /series?minutes=5 지금 run의 최근 시계열 (그래프용, 마스크 좌표는 shapes=true일 때만)
    - POST /viewer          시청 신호 -> control/viewers/<id>.json (그 카메라 작업자가 읽음)
    - GET  /playback-token  그 카메라 채널의 재생 주소 + ES384 토큰 (10분, 로그에 안 남김)
    - 설정은 환경 변수 SMOKE_LIVE_* (없으면 503 not_configured). 비밀키는 SSM에서 처음 한 번 읽는다
        - SMOKE_LIVE_CAMERAS: JSON {카메라 ID: {"name", "channel_arn", "playback_url"}}
    - 화면이 상태 2초, 경보·시계열 5초마다 부름 (카메라 3대). 목록은 2초 캐시,
      파일 본문은 ETag가 같으면 다시 받지 않고, 사진 서명 URL은 5분 동안 같은 값을 돌려준다
"""

import json
import os
import time
import uuid
from datetime import UTC, datetime
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.auth import CurrentUser

router = APIRouter(prefix="/api/smoke-live")

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")
PAUSED_AFTER_S = 30
TOKEN_TTL_S = 600
SNAPSHOT_URL_TTL_S = 600
SNAPSHOT_URL_REUSE_S = 300
LIST_TTL_S = 2.0
VIEWER_FRESH_S = 60  # 화면이 30초마다 신호를 보낸다. 한 번 놓쳐도 세도록 60초
MAX_BODIES = 500

# --------- 설정, S3, SSM ---------


def _now() -> float:
    return time.time()


def _setting(*names: str) -> dict:
    """
    환경 변수 묶음. 하나라도 없으면 503
    """
    values = {n: os.environ.get(n, "") for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        detail = {"code": "not_configured", "message": f"설정이 없음 ({', '.join(missing)})"}
        raise HTTPException(status_code=503, detail=detail)
    return values


CAMERA_FIELDS = ("name", "channel_arn", "playback_url")


def _cameras() -> dict[str, dict]:
    """
    SMOKE_LIVE_CAMERAS (JSON) -> (카메라 ID: 설정), 비었거나 모양이 틀리면 503
    """
    raw = _setting("SMOKE_LIVE_CAMERAS")["SMOKE_LIVE_CAMERAS"]
    try:
        cams = json.loads(raw)
        ok = (
            isinstance(cams, dict)
            and cams
            and all(
                isinstance(c, dict) and all(c.get(f) for f in CAMERA_FIELDS) for c in cams.values()
            )
        )
    except ValueError:
        ok = False
    if not ok:
        detail = {"code": "not_configured", "message": "SMOKE_LIVE_CAMERAS 모양이 틀림"}
        raise HTTPException(status_code=503, detail=detail)
    return cams


def _camera(camera: str) -> dict:
    """
    카메라 하나의 설정. 목록에 없으면 404
    """
    cams = _cameras()
    if camera not in cams:
        detail = {"code": "unknown_camera", "message": f"모르는 카메라 ({camera})"}
        raise HTTPException(status_code=404, detail=detail)
    return cams[camera]


def _bucket(camera: str) -> tuple[str, str]:
    """
    (버킷, 그 카메라의 접두어 smoke-live/<camera>/). 모르는 카메라면 404
    """
    _camera(camera)
    bucket = _setting("SMOKE_LIVE_BUCKET")["SMOKE_LIVE_BUCKET"]
    return bucket, os.environ.get("SMOKE_LIVE_PREFIX", "smoke-live/") + camera + "/"


@lru_cache(maxsize=1)
def _s3():
    import boto3

    return boto3.client("s3", region_name=REGION)


@lru_cache(maxsize=1)
def _ssm():
    import boto3

    return boto3.client("ssm", region_name=REGION)


@lru_cache(maxsize=4)
def _private_key(param: str) -> str:
    """
    재생 토큰 서명 비밀키. 처음 한 번만 SSM에서 읽고 메모리에 둔다
    """
    return _ssm().get_parameter(Name=param, WithDecryption=True)["Parameter"]["Value"]


def iso(t: float) -> str:
    """
    epoch 초 -> "2026-12-07T01:40:00.120Z"
    """
    dt = datetime.fromtimestamp(t, UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def epoch(text: str) -> float:
    """
    "...Z" ISO 문자열 -> epoch 초
    """
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


# ---------- S3 읽기 ------------

_lists: dict[str, tuple[float, list[dict]]] = {}
_bodies: dict[tuple[str, str], bytes] = {}
_urls: dict[str, tuple[float, str]] = {}


def _list(bucket: str, prefix: str) -> list[dict]:
    """
    접두어 아래 파일. LIST_TTL_S초 동안 캐시
    """
    hit = _lists.get(prefix)
    if hit and hit[0] > _now():
        return hit[1]
    out, token = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix} | ({"ContinuationToken": token} if token else {})
        page = _s3().list_objects_v2(**kw)
        out += [{"Key": o["Key"], "ETag": o["ETag"], "LastModified": o.get("LastModified")}
                for o in page.get("Contents", [])]
        token = page.get("NextContinuationToken")
        if not token:
            break
    _lists[prefix] = (_now() + LIST_TTL_S, out)
    return out


def _body(bucket: str, key: str, etag: str) -> bytes:
    """
    파일 본문. 같은 ETag면 다시 받지 않음
    """
    hit = _bodies.get((key, etag))
    if hit is not None:
        return hit
    data = _s3().get_object(Bucket=bucket, Key=key)["Body"].read()
    if len(_bodies) >= MAX_BODIES:
        _bodies.clear()
    _bodies[(key, etag)] = data
    return data


def _read_json(bucket: str, key: str) -> dict | None:
    """
    작은 파일 하나. 없으면 none
    """
    s3 = _s3()
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def _snapshot_url(bucket: str, key: str) -> str:
    """
    경보 사진 서명 URL, 같은 사진은 SNAPSHOT_URL_REUSE_S초 동안 같은 URL을 돌려줌
    """
    hit = _urls.get(key)
    if hit and hit[0] > _now():
        return hit[1]
    url = _s3().generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=SNAPSHOT_URL_TTL_S
    )
    if len(_urls) >= MAX_BODIES:
        _urls.clear()
    _urls[key] = (_now() + SNAPSHOT_URL_REUSE_S, url)
    return url


# --------- 순수 함수 -----------
def event_order(key: str) -> tuple[str, int]:
    """events/lab-pc-20261207T013353Z_3.json -> ("20261207T013353Z", 3): run 시작 시각, 번호"""
    stem = key.rsplit("/", 1)[-1].removesuffix(".json")
    run_id, _, n = stem.rpartition("_")
    return run_id.rsplit("-", 1)[-1], int(n) if n.isdigit() else -1


def with_paused(hb: dict | None, now: float) -> dict:
    """heartbeat + paused. 파일이 없으면 또는 at이 없거나 모양이 틀리면 일시 중지"""
    try:
        at = epoch(hb["at"])
    except (TypeError, KeyError, ValueError, AttributeError):
        return {"paused": True}
    return hb | {"paused": now - at > PAUSED_AFTER_S}


def live_viewers(objs: list[dict], now: float) -> int:
    """
    지금 보는 화면 수: VIEWER_FRESH_S초 안에 고친 시청 신호 파일 수 (탭 하나·카메라 하나가 1)
    """
    fresh = [o for o in objs if o.get("LastModified")]
    return sum(1 for o in fresh if now - o["LastModified"].timestamp() <= VIEWER_FRESH_S)


def run_of(hb) -> str | None:
    """
    heartbeat의 run_id. 파일이 없거나 망가지면 None
    """
    run = hb.get("run_id") if isinstance(hb, dict) else None
    return run if isinstance(run, str) and run else None


def series_window(texts: list[str], minutes: int, shapes: bool) -> list[dict]:
    """
    분 파일 본문들 -> 가장 최근 줄 기준 minutes분 안의 줄 (시각순). shapes=False면 좌표를 뺌
    """
    lines = [json.loads(s) for text in texts for s in text.splitlines() if s.strip()]
    if not lines:
        return []
    lines.sort(key=lambda d: d["at"])
    start = epoch(lines[-1]["at"]) - minutes * 60
    keep = [d for d in lines if epoch(d["at"]) >= start]
    if not shapes:  # 그래프에는 면적·개수만 필요 (5분이면 좌표가 수 MB)
        keep = [{k: v for k, v in d.items() if k not in ("boxes", "polys")} for d in keep]
    return keep


# ---------- 라우트 ----------

CameraQuery = Query(..., description="카메라 ID (GET /cameras)")


@router.get("/cameras")
def cameras(user: CurrentUser) -> dict:
    """
    카메라 목록. 채널 ARN, 재생 주소는 넣지 않음
    """
    return {"cameras": [{"id": k, "name": v["name"]} for k, v in _cameras().items()]}


@router.get("/status")
def status(user: CurrentUser, camera: str = CameraQuery) -> dict:
    """작업자 상태 + 지금 보는 화면 수. paused면 "분석 일시 중지"(streaming-control.md)"""
    bucket, prefix = _bucket(camera)
    hb = _read_json(bucket, prefix + "status/latest.json")
    viewers = live_viewers(_list(bucket, prefix + "control/viewers/"), _now())
    return {"camera": camera} | with_paused(hb, _now()) | {"viewers": viewers}


@router.get("/events")
def events(
    user: CurrentUser, camera: str = CameraQuery, limit: int = Query(20, ge=1, le=50)
) -> dict:
    """
    지금 run의 이벤트. 경보 사진이 있으면 snapshot_url을 더함
    """
    bucket, prefix = _bucket(camera)
    run = run_of(_read_json(bucket, prefix + "status/latest.json"))
    if run is None:
        return {"camera": camera, "run_id": None, "events": []}
    folder = f"{prefix}events/{run}_"  # 지금 run만 (지난 run이 섞이지 않고 목록이 커지지 않음)
    objs = sorted(_list(bucket, folder), key=lambda o: event_order(o["Key"]))
    out = []
    for o in reversed(objs[-limit:]):  # 최신순
        ev = json.loads(_body(bucket, o["Key"], o["ETag"]))
        if ev.get("snapshot"):
            ev["snapshot_url"] = _snapshot_url(bucket, prefix + ev["snapshot"])
        out.append(ev)
    return {"camera": camera, "run_id": run, "events": out}


@router.get("/series")
def series(
    user: CurrentUser,
    camera: str = CameraQuery,
    minutes: int = Query(5, ge=1, le=30),
    shapes: bool = False,
) -> dict:
    """지금 run(heartbeat의 run_id)의 최근 시계열. 작업자를 켠 적이 없으면 빈 목록"""
    bucket, prefix = _bucket(camera)
    run = run_of(_read_json(bucket, prefix + "status/latest.json"))
    if run is None:
        return {"camera": camera, "run_id": None, "lines": []}
    folder = f"{prefix}runs/{run}/series/"
    files = sorted(_list(bucket, folder), key=lambda o: o["Key"])[-(minutes + 1) :]
    texts = [_body(bucket, o["Key"], o["ETag"]).decode("utf-8") for o in files]
    lines = series_window(texts, minutes, shapes)
    return {"camera": camera, "run_id": run, "lines": lines}


class ViewerSignal(BaseModel):
    view_session_id: str
    camera: str


@router.post("/viewer")
def viewer(body: ViewerSignal, user: CurrentUser) -> dict:
    """시청 신호. 사용자 정보는 넣지 않고 페이지가 만든 무작위 UUID와 서버 시각만 쓴다"""
    bucket, prefix = _bucket(body.camera)
    try:
        vid = str(uuid.UUID(body.view_session_id))
    except ValueError:
        detail = {"code": "bad_view_session_id", "message": "UUID가 아니다"}
        raise HTTPException(status_code=400, detail=detail) from None
    record = {"view_session_id": vid, "at": iso(_now())}
    _s3().put_object(
        Bucket=bucket,
        Key=f"{prefix}control/viewers/{vid}.json",
        Body=json.dumps(record).encode("utf-8"),
        ContentType="application/json",
    )
    return record


@router.get("/playback-token")
def playback_token(user: CurrentUser, camera: str = CameraQuery) -> dict:
    """그 카메라 채널의 재생 주소. 토큰은 재생 시작 때만 검사하므로 10분 뒤에도 보던 영상은 계속"""
    import jwt

    cam = _camera(camera)
    param = _setting("SMOKE_LIVE_PLAYBACK_KEY_PARAM")["SMOKE_LIVE_PLAYBACK_KEY_PARAM"]
    exp = int(_now()) + TOKEN_TTL_S
    claims = {
        "aws:channel-arn": cam["channel_arn"],  # 세 채널이 같은 키 쌍, 채널은 이 ARN으로 정해짐
        "aws:access-control-allow-origin": os.environ.get("APP_ORIGIN", "http://localhost:5173"),
        "exp": exp,
    }
    token = jwt.encode(claims, _private_key(param), algorithm="ES384")  # 로그에 남기지 않음
    url = f"{cam['playback_url']}?token={token}"
    return {"camera": camera, "url": url, "expires_at": iso(exp)}
