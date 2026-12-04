"""팀 운영 현황판 배포: build.py 정의로 분석과 대시보드를 만들거나 고친다 (spec 020 research R13).

사람이 WSL에서 실행한다(AGENTS.md). 같은 명령을 다시 실행하면 덮어쓴다(콘솔에서 고친 내용도 사라진다).

    python deploy.py --dry-run     # 정의 JSON만 만들어 out/definition.json에 쓰고 요약을 보여 줌
    python deploy.py               # 분석 → 대시보드 순서로 만들기·고치기, 대시보드는 새 버전을 게시
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import boto3

import build

ANALYSIS_ID = DASHBOARD_ID = "tms-ops-dashboard"
NAME = "팀 운영 현황판"
OWNER = f"arn:aws:quicksight:{build.REGION}:{build.ACCOUNT}:user/default/{build.ACCOUNT}"  # tms-ops-dashboard 변수 quick_admin_user_name과 같게
ANALYSIS_ACTIONS = [
    "quicksight:RestoreAnalysis", "quicksight:UpdateAnalysisPermissions", "quicksight:DeleteAnalysis",
    "quicksight:DescribeAnalysisPermissions", "quicksight:QueryAnalysis", "quicksight:DescribeAnalysis",
    "quicksight:UpdateAnalysis",
]
DASHBOARD_ACTIONS = [
    "quicksight:DescribeDashboard", "quicksight:ListDashboardVersions", "quicksight:UpdateDashboardPermissions",
    "quicksight:QueryDashboard", "quicksight:UpdateDashboard", "quicksight:DeleteDashboard",
    "quicksight:DescribeDashboardPermissions", "quicksight:UpdateDashboardPublishedVersion",
]
VIEWER_ACTIONS = ["quicksight:DescribeDashboard", "quicksight:ListDashboardVersions", "quicksight:QueryDashboard"]
ACCOUNT_NAMESPACE = f"arn:aws:quicksight:{build.REGION}:{build.ACCOUNT}:namespace/default"  # 계정 안 모든 사용자
VIEWER_ROLES = {"READER", "READER_PRO"}
THEME_ACTIONS = [
    "quicksight:DescribeTheme", "quicksight:ListThemeVersions", "quicksight:UpdateTheme", "quicksight:DeleteTheme",
    "quicksight:DescribeThemePermissions", "quicksight:UpdateThemePermissions", "quicksight:ListThemeAliases",
    "quicksight:DescribeThemeAlias", "quicksight:CreateThemeAlias", "quicksight:UpdateThemeAlias",
    "quicksight:DeleteThemeAlias",
]
THEME_ARN = f"arn:aws:quicksight:{build.REGION}:{build.ACCOUNT}:theme/{build.THEME_ID}"
PUBLISH_OPTIONS = {
    "AdHocFilteringOption": {"AvailabilityStatus": "ENABLED"},
    "ExportToCSVOption": {"AvailabilityStatus": "ENABLED"},
    "SheetControlsOption": {"VisibilityState": "EXPANDED"},
}
OUT = Path(__file__).parent / "out" / "definition.json"


def _exists(fn, **kw) -> bool:
    try:
        fn(**kw)
        return True
    except Exception as e:
        if type(e).__name__ == "ResourceNotFoundException":
            return False
        raise


def _wait(describe, key: str, **kw) -> dict:
    for _ in range(60):
        obj = describe(**kw)[key]
        status = (obj.get("Version") or obj).get("Status")
        if status and not status.endswith("IN_PROGRESS"):
            return obj
        time.sleep(3)
    raise TimeoutError(f"{key} 상태가 3분 안에 끝나지 않음")


def _errors(obj: dict) -> list:
    return (obj.get("Version") or obj).get("Errors") or []


def deploy_theme(qs) -> None:
    acct = {"AwsAccountId": build.ACCOUNT}
    t = {**acct, "ThemeId": build.THEME_ID, "Name": "TMS 운영", "BaseThemeId": "CLASSIC",
         "Configuration": build.THEME}
    if _exists(qs.describe_theme, **acct, ThemeId=build.THEME_ID):
        qs.update_theme(**t)
        print("테마 새 버전 요청")
    else:
        qs.create_theme(**t, Permissions=[{"Principal": OWNER, "Actions": THEME_ACTIONS}])
        print("테마 만들기 요청")
    obj = _wait(qs.describe_theme, "Theme", **acct, ThemeId=build.THEME_ID)
    status = obj["Version"]["Status"]
    print(f"테마 {status}")
    if status != "CREATION_SUCCESSFUL":
        print(json.dumps(_errors(obj), ensure_ascii=False, indent=2))
        sys.exit(1)


def share_with_account(qs) -> None:
    """대시보드 보기 공유 두 겹.

    - 계정 링크 공유: 계정의 모든 Quick 사용자가 주소로 바로 연다. 나중에 등록한 사람도 따로 할 일 없음.
    - 독자 직접 공유: 링크 공유만으로는 Quick 첫 화면 목록에 뜨지 않아, 지금 등록된 독자에게도 준다.
      늦게 등록한 사람은 주소로 보면 되고, 목록에도 띄우려면 --share-only를 한 번 더 돌린다.
    """
    acct = {"AwsAccountId": build.ACCOUNT}
    readers = [u for u in qs.list_users(**acct, Namespace="default")["UserList"] if u.get("Role") in VIEWER_ROLES]
    grant = {"GrantLinkPermissions": [{"Principal": ACCOUNT_NAMESPACE, "Actions": VIEWER_ACTIONS}]}
    if readers:
        grant["GrantPermissions"] = [{"Principal": u["Arn"], "Actions": VIEWER_ACTIONS} for u in readers]
    qs.update_dashboard_permissions(**acct, DashboardId=DASHBOARD_ID, **grant)
    print(f"대시보드 공유: 계정 링크 + 독자 {len(readers)}명 직접 (보기만) — "
          f"https://{build.REGION}.quicksight.aws.amazon.com/sn/dashboards/{DASHBOARD_ID}")


def deploy(qs, definition: dict) -> None:
    acct = {"AwsAccountId": build.ACCOUNT}
    deploy_theme(qs)

    # 분석 (작성자가 콘솔에서 열어 보는 용도)
    a = {**acct, "AnalysisId": ANALYSIS_ID, "Name": NAME, "Definition": definition, "ThemeArn": THEME_ARN}
    if _exists(qs.describe_analysis, **acct, AnalysisId=ANALYSIS_ID):
        qs.update_analysis(**a)
        print("분석 고침 요청")
    else:
        qs.create_analysis(**a, Permissions=[{"Principal": OWNER, "Actions": ANALYSIS_ACTIONS}])
        print("분석 만들기 요청")
    obj = _wait(qs.describe_analysis, "Analysis", **acct, AnalysisId=ANALYSIS_ID)
    print(f"분석 {obj['Status']}")
    if _errors(obj):
        print(json.dumps(_errors(obj), ensure_ascii=False, indent=2))
        sys.exit(1)

    # 대시보드 (팀이 보는 화면)
    d = {**acct, "DashboardId": DASHBOARD_ID, "Name": NAME, "Definition": definition, "ThemeArn": THEME_ARN,
         "DashboardPublishOptions": PUBLISH_OPTIONS}
    if _exists(qs.describe_dashboard, **acct, DashboardId=DASHBOARD_ID):
        resp = qs.update_dashboard(**d)
        print("대시보드 새 버전 요청")
    else:
        resp = qs.create_dashboard(**d, Permissions=[{"Principal": OWNER, "Actions": DASHBOARD_ACTIONS}])
        print("대시보드 만들기 요청")
    version = int(resp["VersionArn"].rsplit("/", 1)[1])
    obj = _wait(qs.describe_dashboard, "Dashboard", **acct, DashboardId=DASHBOARD_ID, VersionNumber=version)
    status = obj["Version"]["Status"]
    print(f"대시보드 버전 {version} {status}")
    if _errors(obj) or status != "CREATION_SUCCESSFUL":
        print(json.dumps(_errors(obj), ensure_ascii=False, indent=2))
        sys.exit(1)
    qs.update_dashboard_published_version(**acct, DashboardId=DASHBOARD_ID, VersionNumber=version)
    share_with_account(qs)
    print(f"버전 {version} 게시. https://{build.REGION}.quicksight.aws.amazon.com/sn/dashboards/{DASHBOARD_ID}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="정의 JSON만 만들고 Quick은 건드리지 않음")
    p.add_argument("--share-only", action="store_true", help="배포 없이 공유만 다시 줌(계정 링크 + 지금 등록된 독자)")
    args = p.parse_args()
    if args.share_only:
        share_with_account(boto3.client("quicksight", region_name=build.REGION))
        return

    definition = build.definition()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(definition, ensure_ascii=False, indent=2), encoding="utf-8")
    n_visuals = sum(len(s["Visuals"]) for s in definition["Sheets"])
    print(f"정의: 시트 {len(definition['Sheets'])}, 시각화 {n_visuals}, 계산 필드 {len(definition['CalculatedFields'])} → {OUT}")
    if args.dry_run:
        return
    deploy(boto3.client("quicksight", region_name=build.REGION), definition)


if __name__ == "__main__":
    main()
