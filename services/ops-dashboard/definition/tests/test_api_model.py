"""정의를 Quick API 모델(botocore)로 검사한다. AWS를 부르지 않는다.

botocore 기본 검사(필수·형식·길이)에 더해, botocore가 보지 않는 선택지 값(enum)도 본다.
식 문법(sumIf 등)과 시각화 규칙은 Quick만 알 수 있어 배포 때 검사된다.
"""
import pytest

botocore = pytest.importorskip("botocore.session")
from botocore.validate import ParamValidator

import build
import deploy

MODEL = botocore.get_session().get_service_model("quicksight")


def _enum_errors(value, shape, path="") -> list[str]:
    out = []
    if shape.type_name == "structure" and isinstance(value, dict):
        for k, v in value.items():
            if k in shape.members:
                out += _enum_errors(v, shape.members[k], f"{path}.{k}")
    elif shape.type_name == "list" and isinstance(value, list):
        for i, v in enumerate(value):
            out += _enum_errors(v, shape.member, f"{path}[{i}]")
    elif shape.type_name == "string" and shape.enum and value not in shape.enum:
        out.append(f"{path}: {value!r} not in {shape.enum[:8]}")
    return out


@pytest.mark.parametrize("op,params", [
    ("CreateAnalysis", {"AwsAccountId": build.ACCOUNT, "AnalysisId": "x", "Name": "n",
                        "Definition": build.definition(), "ThemeArn": deploy.THEME_ARN}),
    ("CreateDashboard", {"AwsAccountId": build.ACCOUNT, "DashboardId": "x", "Name": "n",
                         "Definition": build.definition(), "DashboardPublishOptions": deploy.PUBLISH_OPTIONS}),
    ("CreateTheme", {"AwsAccountId": build.ACCOUNT, "ThemeId": "x", "Name": "n", "BaseThemeId": "CLASSIC",
                     "Configuration": build.THEME}),
])
def test_matches_quick_api_model(op, params):
    shape = MODEL.operation_model(op).input_shape
    report = ParamValidator().validate(params, shape)
    assert not report.has_errors(), report.generate_report()
    assert _enum_errors(params, shape) == []
