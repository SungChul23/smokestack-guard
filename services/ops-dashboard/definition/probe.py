"""배포가 Quick 내부 오류(INTERNAL_FAILURE)로만 실패할 때 원인 찾기.

정의에서 기능을 하나씩 빼거나 하나만 남긴 임시 분석(tms-ops-probe-*)을 만들어 어느 변형이 실패하는지 본다.
끝나면 임시 분석을 모두 지운다(복구 기간 없이). 실제 분석·대시보드는 건드리지 않는다. 사람이 실행한다.

    python probe.py
"""
from __future__ import annotations

import copy
import re
import time

import boto3

import build
import deploy

ACCT = {"AwsAccountId": build.ACCOUNT}
PREFIX = "tms-ops-probe-"


def _strip(o, key):
    if isinstance(o, dict):
        o.pop(key, None)
        for v in o.values():
            _strip(v, key)
    elif isinstance(o, list):
        for v in o:
            _strip(v, key)
    return o


def _plain_text(d):
    for s in d["Sheets"]:
        for t in s.get("TextBoxes", []):
            t["Content"] = "<text-box>" + re.sub(r"<[^>]+>", " ", t["Content"]).strip() + "</text-box>"
    return d


MINI_SHEET = {
    "SheetId": "probe", "Name": "probe", "ContentType": "INTERACTIVE",
    "Visuals": [build.table("probe-t", "probe", [build.dim("probe-i", "score", "item")],
                            [build.num("probe-n", "score", "tp")], {"probe-i": "item"})],
}


def _calcs_only(d, names=None):
    d["Sheets"] = [copy.deepcopy(MINI_SHEET)]
    if names is not None:
        d["CalculatedFields"] = [c for c in d["CalculatedFields"] if c["Name"] in names]
    return d


def variants() -> dict[str, tuple[dict, bool]]:
    """이름 → (정의, 테마 사용)"""
    base = build.definition()
    v = {
        "full": (copy.deepcopy(base), True),
        "no-theme": (copy.deepcopy(base), False),
        "plain-text": (_plain_text(copy.deepcopy(base)), True),
        "no-cond-format": (_strip(copy.deepcopy(base), "ConditionalFormatting"), True),
        "no-ref-line": (_strip(copy.deepcopy(base), "ReferenceLines"), True),
        "calcs-only": (_calcs_only(copy.deepcopy(base)), False),
        "bare": (_strip(_strip(_plain_text(copy.deepcopy(base)), "ConditionalFormatting"), "ReferenceLines"), False),
    }
    for s in base["Sheets"]:
        d = copy.deepcopy(base)
        d["Sheets"] = [copy.deepcopy(s)]
        v[f"sheet-{s['SheetId']}"] = (d, True)
    return v


def run(qs, cases: dict[str, tuple[dict, bool]]) -> dict[str, str]:
    for name, (d, theme) in cases.items():
        aid = PREFIX + name
        try:
            qs.delete_analysis(**ACCT, AnalysisId=aid, ForceDeleteWithoutRecovery=True)
            time.sleep(1)
        except Exception:  # noqa: BLE001, S110 - 없으면 넘어간다
            pass
        kw = {**ACCT, "AnalysisId": aid, "Name": aid, "Definition": d,
              "Permissions": [{"Principal": deploy.OWNER, "Actions": deploy.ANALYSIS_ACTIONS}]}
        if theme:
            kw["ThemeArn"] = deploy.THEME_ARN
        try:
            qs.create_analysis(**kw)
        except Exception as e:  # noqa: BLE001
            cases[name] = (d, theme, f"요청 거부: {type(e).__name__}: {str(e)[:300]}")
    out = {}
    for name, val in cases.items():
        aid = PREFIX + name
        if len(val) == 3:
            out[name] = val[2]
            continue
        for _ in range(60):
            a = qs.describe_analysis(**ACCT, AnalysisId=aid)["Analysis"]
            if not a["Status"].endswith("IN_PROGRESS"):
                break
            time.sleep(3)
        errs = "; ".join(f"{e.get('Type')}: {e.get('Message', '')[:200]}" for e in a.get("Errors") or [])
        out[name] = a["Status"] + (f"  {errs}" if errs else "")
    return out


def main() -> None:
    qs = boto3.client("quicksight", region_name=build.REGION)
    created = []
    try:
        cases = variants()
        created += list(cases)
        result = run(qs, dict(cases))
        for k, r in result.items():
            print(f"{k:16s} {r}")
        if "SUCCESSFUL" not in result["calcs-only"]:
            print("\n계산 필드를 하나씩:")
            singles = {f"calc-{c['Name'].replace('_', '-')}": (_calcs_only(build.definition(), {c["Name"]}), False)
                       for c in build.definition()["CalculatedFields"]}
            created += list(singles)
            for k, r in run(qs, singles).items():
                print(f"{k:24s} {r}")
    finally:
        for name in created:
            try:
                qs.delete_analysis(**ACCT, AnalysisId=PREFIX + name, ForceDeleteWithoutRecovery=True)
            except Exception:  # noqa: BLE001, S110
                pass
        print(f"\n임시 분석 {len(created)}개 지움")


if __name__ == "__main__":
    main()
