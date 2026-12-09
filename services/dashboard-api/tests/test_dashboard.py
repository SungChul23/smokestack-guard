"""화면용 읽기 라우트·즐겨찾기 (spec 318). DB는 가짜 연결로 대신한다."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import dashboard
from app.db import DbUnavailable, get_conn
from app.main import app
from tests.test_auth import cognito as _cognito  # noqa: F401  (autouse 픽스처)
from tests.test_auth import token

LATEST = datetime(2026, 11, 10, 23, 30)
client = TestClient(app)


def member(**over):
    return {"Authorization": f"Bearer {token(**{'cognito:groups': ['members']} | over)}"}


# ── 순수 함수 ────────────────────────────────────────────────────

STACKS = [("a|S1|1", "100", "1"), ("a|S1|1b", "100", "1"), ("b|S2|2", "200", "2")]


def test_stack_keys_make_unique_screen_keys():
    keys = dashboard.stack_keys(STACKS)
    assert keys["a|S1|1"][0] == "100:1"
    assert keys["a|S1|1b"][0] == "100:1-2"  # 같은 사업장·번호가 겹치면 -2
    assert keys["b|S2|2"] == ("200:2", "2")


def test_build_sites_shortens_sido_and_skips_without_coordinates():
    keys = dashboard.stack_keys(STACKS)
    rows = [
        ("100", "가공장", "서울특별시", None, "서울특별시 중구 세종대로 1", 37.5, 127.0, "a|S1|1"),
        ("100", "가공장", "서울특별시", None, "서울특별시 중구 세종대로 1", 37.5, 127.0, "a|S1|1b"),
        ("200", "나공장", "경기도", "수원시", "", None, None, "b|S2|2"),  # 좌표 없음
    ]
    sites = dashboard.build_sites(rows, keys)
    assert len(sites) == 1
    assert sites[0] | {"stacks": None} == {
        "id": "100",
        "name": "가공장",
        "sido": "서울",
        "sigungu": "중구",
        "address": "서울특별시 중구 세종대로 1",
        "lon": 127.0,
        "lat": 37.5,
        "stacks": None,
    }
    assert [s["key"] for s in sites[0]["stacks"]] == ["100:1", "100:1-2"]


def test_build_day_48_slots_raw_text_and_latest_limit():
    keys = dashboard.stack_keys(STACKS)
    t = lambda n: LATEST - timedelta(minutes=30 * n)  # noqa: E731
    rows = [
        ("a|S1|1", "nox", t(0), 45.2, 100.0, None, "값", 0),
        (
            "a|S1|1",
            "nox",
            t(1),
            None,
            None,
            "미수신",
            "미수신",
            3,
        ),  # 상태 칸: 값은 null, 문구를 준다
        ("a|S1|1", "nox", t(2), 40.0, 90.0, None, "값", 0),  # 정수 값은 .0 없이
        ("a|S1|1", "sox", t(0), 10.0, 50.0, None, "값", 0),
        ("a|S1|1", "nox", t(60), 1.0, 1.0, None, "값", 0),  # 창 밖은 버린다
        ("zz|X|9", "nox", t(0), 1.0, 1.0, None, "값", 0),  # 사업장 연결 없는 굴뚝
    ]
    day = dashboard.build_day(LATEST, rows, keys)
    assert len(day["times"]) == 48
    assert day["times"][-1] - day["times"][-2] == 30 * 60 * 1000
    assert day["times"][-1] == dashboard.epoch_ms(LATEST)
    s = day["stacks"]["100:1"]
    assert s["nox"][47] == "45.2" and s["nox"][46] == "미수신" and s["nox"][45] == "40"
    assert s["noxLimit"] == "100" and s["soxLimit"] == "50"  # 가장 최근 기준값
    assert s["nox"][0] is None
    assert list(day["stacks"]) == ["100:1"]
    assert "noxLimitAt" not in s


def test_build_day_keeps_the_same_shape_and_grows_with_the_item_list():
    keys = dashboard.stack_keys(STACKS)
    rows = [
        ("a|S1|1", "nox", LATEST, 45.0, 100.0, None, "값", 0),
        ("a|S1|1", "dust", LATEST, 3.5, 10.0, None, "값", 0),
    ]
    now = dashboard.build_day(LATEST, rows, keys)["stacks"]["100:1"]
    # 기본(ITEMS)은 지금 화면 모양 그대로, 모르는 물질은 버린다
    assert sorted(now) == ["nox", "noxLimit", "sox", "soxLimit"]
    five = dashboard.build_day(LATEST, rows, keys, items=("nox", "sox", "dust", "hcl", "hf"))[
        "stacks"
    ]["100:1"]
    assert (
        five["dust"][47] == "3.5"
        and five["dustLimit"] == "10"
        and five["hcl"] == [None] * 48
        and five["hfLimit"] is None
    )
    assert not any(k.endswith("LimitAt") for k in five)


def test_build_decisions_uses_screen_keys_and_keeps_nulls():
    keys = dashboard.stack_keys(STACKS)
    rows = [
        ("a|S1|1", "nox", "경고", "current_warn", 0.64, 83.1, LATEST, "v1"),
        ("a|S1|1", "sox", "판단 보류", "status_not_ok", None, None, LATEST, "v1"),
        (
            "zz|X|9",
            "nox",
            "초과",
            "current_exceed",
            None,
            120.0,
            LATEST,
            "v1",
        ),  # 사업장 연결 없는 굴뚝
    ]
    d = dashboard.build_decisions(rows, keys)
    assert list(d["items"]) == ["100:1"] and d["rules_version"] == "v1"
    assert d["items"]["100:1"]["nox"] == {
        "stage": "경고",
        "rule": "current_warn",
        "prob": 0.64,
        "ratio": 83.1,
        "at": dashboard.epoch_ms(LATEST),
    }
    assert (
        d["items"]["100:1"]["sox"]["prob"] is None and d["items"]["100:1"]["sox"]["ratio"] is None
    )
    assert d["as_of"] == {"nox": dashboard.epoch_ms(LATEST), "sox": dashboard.epoch_ms(LATEST)}


def test_epoch_is_kst():
    assert dashboard.epoch_ms(datetime(1970, 1, 1, 9, 0)) == 0  # 한국 09:00 = UTC 00:00


# ── 라우트 ───────────────────────────────────────────────────────


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeConn:
    def __init__(self, tables=None):
        self.tables = tables or {}
        self.sql: list[tuple] = []
        self.favs: set[tuple] = set()
        self.commits = 0

    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        s = " ".join(sql.split())
        if s.startswith("SELECT target FROM app.user_favorite"):
            return FakeResult([(t,) for (u, t) in sorted(self.favs) if u == params[0]])
        if s.startswith("INSERT INTO app.user_favorite"):
            self.favs.add(tuple(params))
        elif s.startswith("DELETE FROM app.user_favorite"):
            self.favs.discard(tuple(params))
        elif s.startswith("SELECT it.item, (SELECT max(d.measured_at) FROM ml.decision d"):
            return FakeResult(self.tables.get("decision_latest", []))
        elif "JOIN ml.decision d" in s:
            return FakeResult(self.tables.get("decisions", []))
        elif s.startswith("SELECT max(measured_at)"):
            return FakeResult([(self.tables.get("latest"),)])
        elif "FROM ref.v_stack v WHERE" in s:
            return FakeResult(STACKS)
        elif "FROM ref.site si" in s:
            return FakeResult(self.tables.get("sites", []))
        elif s.startswith("SELECT it.item FROM unnest"):  # 굴뚝이 재는 물질(023)
            return FakeResult([(i,) for i in self.tables.get("measured", ["nox", "sox"])])
        elif "FROM obs.measurement_30m m" in s:
            want = params[-1] if params and isinstance(params[-1], list) else None
            rows = self.tables.get("rows", [])
            return FakeResult([r for r in rows if want is None or r[1] in want])
        return FakeResult([])

    def commit(self):
        self.commits += 1


@pytest.fixture
def conn():
    dashboard._cache.clear()
    c = FakeConn(
        {
            "latest": LATEST,
            "sites": [("100", "가공장", "서울특별시", "중구", "", 37.5, 127.0, "a|S1|1")],
            "rows": [("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0)],
        }
    )
    app.dependency_overrides[get_conn] = lambda: c
    yield c
    app.dependency_overrides.clear()


def test_routes_need_login_and_membership(conn):
    assert client.get("/api/sites").status_code == 401
    r = client.get(
        "/api/sites", headers={"Authorization": f"Bearer {token()}"}
    )  # 로그인은 했지만 회원이 아님
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_member"


def test_sites_and_day(conn):
    r = client.get("/api/sites", headers=member())
    assert r.status_code == 200 and r.json()[0]["stacks"] == [{"key": "100:1", "code": "1"}]
    d = client.get("/api/day", headers=member()).json()
    assert len(d["times"]) == 48 and d["stacks"]["100:1"]["nox"][47] == "45.2"


def test_day_is_cached_while_latest_slot_is_the_same(conn):
    client.get("/api/day", headers=member())
    n = len(_obs_sql(conn))
    client.get("/api/day", headers=member())
    client.get("/api/day", headers=member())
    assert len(_obs_sql(conn)) == n == 1
    conn.tables["latest"] = LATEST + timedelta(minutes=30)  # 새 시각이 적재되면 다시 만든다
    client.get("/api/day", headers=member())
    assert len(_obs_sql(conn)) == 2


def test_series_spans_everything_the_stack_has(conn):
    first = LATEST - timedelta(days=3)
    conn.tables["rows"] = [
        ("a|S1|1", "nox", first, 10.0, 100.0, None, "값", 0),
        ("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0),
        ("a|S1|1", "sox", LATEST, 5.0, 50.0, None, "값", 0),
    ]
    r = client.get("/api/series", params={"stack": "100:1"}, headers=member())
    assert r.status_code == 200
    d = r.json()
    assert len(d["times"]) == 3 * 48 + 1  # 첫 관측부터 최신까지 30분 칸
    s = d["stacks"]["100:1"]
    assert s["nox"][0] == "10" and s["nox"][-1] == "45.2" and s["sox"][-1] == "5"
    assert s["nox"][1] is None and s["noxLimit"] == "100"
    assert d["times"][-1] == dashboard.epoch_ms(LATEST)


def test_series_is_cached_per_stack_and_checks_the_stack(conn):
    client.get("/api/series", params={"stack": "100:1"}, headers=member())
    client.get("/api/series", params={"stack": "100:1"}, headers=member())
    n = sum(
        "m.stack_key = %s" in q[0] and "unnest" not in q[0] and "v_stack" not in q[0]
        for q in conn.sql
    )
    assert n == 1  # 같은 시각이면 다시 읽지 않는다(재는 물질 조회는 빼고 센다)
    r = client.get("/api/series", params={"stack": "999:9"}, headers=member())
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_stack"
    assert client.get("/api/series", params={"stack": "100:1"}).status_code == 401


def test_series_without_rows_or_data_is_404(conn):
    conn.tables["rows"] = []
    r = client.get("/api/series", params={"stack": "100:1"}, headers=member())
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_data"
    conn.tables["latest"] = None
    r = client.get("/api/series", params={"stack": "100:1"}, headers=member())
    assert r.status_code == 404


def test_cache_keeps_only_the_newest_series(conn, monkeypatch):
    monkeypatch.setattr(dashboard, "MAX_CACHED_SERIES", 2)
    for i in range(4):
        dashboard._cached(f"series:{i}", 1, 60, lambda: {}, limit=dashboard.MAX_CACHED_SERIES)
    assert [k for k in dashboard._cache if k.startswith("series:")] == ["series:2", "series:3"]


def test_day_without_observations_is_404(conn):
    conn.tables["latest"] = None
    r = client.get("/api/day", headers=member())
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_data"


def test_db_off_is_503(conn):
    def boom():
        raise DbUnavailable("DB가 꺼져 있다 (DB_HOST 없음)")
        yield  # pragma: no cover

    app.dependency_overrides[get_conn] = boom
    r = client.get("/api/sites", headers=member())
    assert r.status_code == 503


def test_favorites_are_per_user_sub(conn):
    h1, h2 = member(sub="u1"), member(sub="u2")
    assert client.get("/api/favorites", headers=h1).json() == {"targets": []}
    assert client.put("/api/favorites/100", headers=h1).json() == {"targets": ["100"]}
    client.put("/api/favorites/100", headers=h1)  # 두 번 눌러도 그대로
    client.put("/api/favorites/200", headers=h2)
    assert client.get("/api/favorites", headers=h1).json() == {"targets": ["100"]}
    assert client.get("/api/favorites", headers=h2).json() == {"targets": ["200"]}
    assert client.delete("/api/favorites/100", headers=h1).json() == {"targets": []}
    assert conn.commits >= 3


def test_favorite_target_is_validated(conn):
    assert client.put("/api/favorites/" + "x" * 300, headers=member()).status_code == 400


# ── AI 판정 (spec 324) ──────────────────────────────────────────


def test_decisions_need_login(conn):
    assert client.get("/api/decisions").status_code == 401


def test_decisions_empty_before_any_inference(conn):
    assert client.get("/api/decisions", headers=member()).json() == {
        "as_of": {},
        "items": {},
        "rules_version": None,
    }


def test_decisions_are_cached_per_latest_time(conn):
    conn.tables["decision_latest"] = [("nox", LATEST)]
    conn.tables["decisions"] = [
        ("a|S1|1", "nox", "주의", "current_caution", 0.4, 71.0, LATEST, "v1")
    ]
    r = client.get("/api/decisions", headers=member()).json()
    assert r["items"]["100:1"]["nox"]["stage"] == "주의"
    client.get("/api/decisions", headers=member())
    n = sum("JOIN ml.decision d" in " ".join(q[0].split()) for q in conn.sql)
    assert n == 1
    conn.tables["decision_latest"] = [
        ("nox", LATEST + timedelta(minutes=30))
    ]  # 새 판정이 오면 다시 만든다
    client.get("/api/decisions", headers=member())
    assert sum("JOIN ml.decision d" in " ".join(q[0].split()) for q in conn.sql) == 2


# ── 물질 확장 (spec 023) ───────────────────────────────────────


def _obs_sql(conn):
    return [
        (" ".join(q.split()), p)
        for q, p in conn.sql
        if "FROM obs.measurement_30m m" in q and "unnest" not in q and "ref.v_stack" not in q
    ]


def test_parse_items_defaults_sorts_and_rejects():
    assert dashboard.parse_items(None) == ("nox", "sox")
    assert dashboard.parse_items("hcl,tsp") == ("tsp", "hcl")  # 고정 순서
    assert dashboard.parse_items(" tsp , tsp ") == ("tsp",)
    for bad in ("", ",", "pm10", "tsp,pm10"):
        with pytest.raises(dashboard.HTTPException) as e:
            dashboard.parse_items(bad)
        assert e.value.status_code == 400 and e.value.detail["code"] == "bad_item"


def test_all_items_match_silver_order():
    import ast
    import re
    from pathlib import Path

    # C의 Silver 물질 목록(저장소 루트 src/). API 이미지에는 그 패키지가 없어 파일에서 읽는다
    src = Path(__file__).resolve().parents[3] / "src/smokestack_guard/silver/ktms.py"
    if not src.exists():
        pytest.skip("저장소 루트의 Silver 코드가 없다")
    silver = ast.literal_eval(
        re.search(r"^ITEMS = (\[.*?\])", src.read_text(encoding="utf-8"), re.M).group(1)
    )
    assert list(dashboard.ALL_ITEMS) == silver
    assert dashboard.ITEMS == ("nox", "sox")


def test_day_reads_only_main_items(conn):
    conn.tables["rows"] = [
        ("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0),
        ("a|S1|1", "tsp", LATEST, 3.0, 20.0, None, "값", 0),
    ]
    d = client.get("/api/day", headers=member()).json()
    ((sql, params),) = _obs_sql(conn)
    assert "m.item = ANY(%s)" in sql and params[-1] == ["nox", "sox"]  # 읽을 때부터 거른다
    assert set(d["stacks"]["100:1"]) == {"nox", "noxLimit", "sox", "soxLimit"}


def test_series_default_is_main_items_with_measured_list(conn):
    conn.tables["measured"] = ["hcl", "nox", "tsp"]
    conn.tables["rows"] = [
        ("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0),
        ("a|S1|1", "tsp", LATEST, 3.0, 20.0, None, "값", 0),
    ]
    d = client.get("/api/series", params={"stack": "100:1"}, headers=member()).json()
    ((sql, params),) = _obs_sql(conn)
    assert "m.item = ANY(%s)" in sql and params[-1] == ["nox", "sox"]
    assert set(d["stacks"]["100:1"]) == {"nox", "noxLimit", "sox", "soxLimit"}
    assert d["measured_items"] == ["nox", "tsp", "hcl"]  # 고정 순서


def test_series_returns_only_chosen_items(conn):
    conn.tables["rows"] = [
        ("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0),
        ("a|S1|1", "tsp", LATEST, 3.0, 20.0, None, "값", 0),
        ("a|S1|1", "hcl", LATEST, None, None, "미수신", "미수신", 3),
    ]
    r = client.get("/api/series", params={"stack": "100:1", "items": "hcl,tsp"}, headers=member())
    assert r.status_code == 200
    s = r.json()["stacks"]["100:1"]
    assert set(s) == {"tsp", "tspLimit", "hcl", "hclLimit"}
    assert s["tsp"][-1] == "3" and s["tspLimit"] == "20"
    assert s["hcl"][-1] == "미수신" and s["hclLimit"] is None  # 0으로 채우지 않는다
    assert _obs_sql(conn)[0][1][-1] == ["tsp", "hcl"]


def test_series_bad_item_is_400_and_missing_item_is_404(conn):
    r = client.get("/api/series", params={"stack": "100:1", "items": "pm10"}, headers=member())
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_item"
    r = client.get("/api/series", params={"stack": "100:1", "items": "hf"}, headers=member())
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_data"


def test_series_cache_is_per_item_list(conn):
    conn.tables["rows"] = [
        ("a|S1|1", "nox", LATEST, 45.2, 100.0, None, "값", 0),
        ("a|S1|1", "tsp", LATEST, 3.0, 20.0, None, "값", 0),
    ]
    a = client.get("/api/series", params={"stack": "100:1"}, headers=member()).json()
    b = client.get(
        "/api/series", params={"stack": "100:1", "items": "tsp"}, headers=member()
    ).json()
    c = client.get(
        "/api/series", params={"stack": "100:1", "items": "tsp"}, headers=member()
    ).json()
    assert "nox" in a["stacks"]["100:1"] and "tsp" in b["stacks"]["100:1"] and b == c
    assert len(_obs_sql(conn)) == 2  # 세 번째는 캐시


def test_stack_list_keeps_only_site_list_or_main_item_stacks():
    """먼지 전용 굴뚝이 들어와도 기존 굴뚝의 화면 키(-2 순서)가 바뀌지 않게 목록을 제한한다(023)."""
    sql = " ".join(dashboard.STACK_SQL.split())
    assert "v.source = 'site_list'" in sql and "m.item IN ('nox', 'sox')" in sql
    # 같은 사업장·번호에 이름순으로 앞서는 먼지 전용 굴뚝이 섞이면 기존 키가 밀린다
    old = [("b|S1|1", "100", "1"), ("c|S1|1", "100", "1")]
    dust_only = ("a|S1|1", "100", "1")
    assert dashboard.stack_keys(old)["b|S1|1"][0] == "100:1"
    assert dashboard.stack_keys([*old, dust_only])["b|S1|1"][0] == "100:1-2"
