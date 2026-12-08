"""AI 판정 결과(spec 019 ml.*)를 사람이 읽는 말로 바꾸는 표(spec 324).

판정 이유(rules.json 규칙 이름)·설명 피처(C의 ML-ready 칼럼 이름)는 운영 RDS 실제 목록(2026-12-03)을 덮는다.
모르는 이름은 원래 이름 그대로 보인다(모델·규칙이 바뀌어도 답이 깨지지 않게).
"""

from __future__ import annotations

# 단계 순서(정렬용): 초과 > 위험 > 경고 > 주의 > 정상 > 판단 보류
STAGE_ORDER = {"초과": 5, "위험": 4, "경고": 3, "주의": 2, "정상": 1, "판단 보류": 0}
ALERT_STAGES = ("주의", "경고", "위험", "초과")

RULE_KO = {
    "normal": "정상 범위",
    "status_not_ok": "측정 상태 이상(점검·교정·미수신 등)",
    "insufficient_history": "판정에 필요한 이력이 부족함",
    "current_caution": "지금 비율이 기준의 70% 이상",
    "current_warn": "지금 비율이 기준의 80% 이상",
    "current_danger": "지금 비율이 기준의 90% 이상",
    "current_exceed": "지금 비율이 기준의 100% 이상",
    # 판정 규칙 v2(E #123, 운영 2026-12-07 18:32~). v1 이름(status_not_ok·insufficient_history)은 그 전 판정 행에 남아 있어 지우지 않는다
    "observation_invalid": "측정 상태 이상 또는 값 없음(점검·교정·미수신 등)",
    "model_entry": "AI가 60분 안에 기준 90% 진입을 예측함",
}
AI_WARN_RULES = frozenset({"model_entry"})  # 단계를 모델 예측이 정한 규칙(v2부터). 실측 규칙보다 앞에 있어 지금 80~90%인 굴뚝도 여기로 온다


def stage_label(stage: str | None, rule: str | None) -> str:
    """단계 + 무엇이 정했나(12-07 v2). 모델이 올린 단계는 '경고'라는 말 없이 'AI 사전 예측'으로 부른다:
    판정 표의 stage는 '경고'지만 실측 경고(80% 이상)·에이전트 등급제의 경고(실측 80~90%)와 겹치면 개수가 섞여 읽힌다(12-07 결정).
    실측 경고는 '경고(실측 80% 이상)'. 나머지 단계는 그대로."""
    if str(rule or "") in AI_WARN_RULES:
        return "AI 사전 예측"
    if rule == "current_warn":
        return f"{stage}(실측 80% 이상)"
    return str(stage or "-")

# 피처 → (문구, 단위). 단위가 '%'면 기준 대비 비율, ''면 값 그대로(시간 주기 등은 값을 보이지 않는다: None)
FEATURE_KO: dict[str, tuple[str, str | None]] = {
    "ratio_pct": ("지금 비율", "%"),
    "headroom_pct": ("90% 위험선까지 여유", "%p"),  # 12-08 E 요청 05: 기준(100%)이 아니라 90% 위험선까지
    "ratio_rolling_max_3h": ("최근 3시간 최고 비율", "%"),
    "ratio_rolling_mean_1h": ("최근 1시간 평균 비율", "%"),
    "ratio_rolling_mean_3h": ("최근 3시간 평균 비율", "%"),
    "ratio_rolling_std_3h": ("최근 3시간 비율의 출렁임(표준편차)", "%p"),
    "ratio_range_3h": ("최근 3시간 비율 폭(최고−최저)", "%p"),
    "ratio_slope_3h": ("최근 3시간 비율 기울기", "%p/30분"),  # 12-08 E 요청 05: 30분 칸 기준 기울기
    "ratio_acceleration": ("비율 변화의 가속", "%p"),
    "ratio_diff_30m": ("30분 전보다 바뀐 비율", "%p"),
    "ratio_diff_60m": ("1시간 전보다 바뀐 비율", "%p"),
    "ratio_lag_30m": ("30분 전 비율", "%"),
    "ratio_lag_60m": ("1시간 전 비율", "%"),
    "ratio_lag_90m": ("1시간 30분 전 비율", "%"),
    "ratio_lag_120m": ("2시간 전 비율", "%"),
    "ratio_lag_150m": ("2시간 30분 전 비율", "%"),
    "rise_count_3h": ("최근 3시간 오른 횟수", "회"),
    "hour_sin": ("시간대", None),
    "hour_cos": ("시간대", None),
    "day_of_week": ("요일", None),
    "month_sin": ("계절(월)", None),
    "month_cos": ("계절(월)", None),
}

BASIS_NOTE = "원인 확정이 아니라 모델이 본 근거 후보입니다."
PROB_NOTE = "진입 점수는 60분 안에 기준의 90%에 들어설지에 대한 모델 점수(참고)입니다. 실제 발생 확률로 단정할 수 없고 판정도 아닙니다."  # 12-08 E 요청: 보정 검증 전이라 확률로 단정하지 않는다


def rule_ko(name: str | None) -> str:
    return RULE_KO.get(str(name or ""), str(name or "-"))


def feature_ko(name: str) -> tuple[str, str | None]:
    return FEATURE_KO.get(name, (name, ""))


def feature_text(name: str, value: float | None, contribution: float | None, kind: str = "clf") -> str:
    """'최근 3시간 최고 비율 95%(진입 점수를 높임)'. 기여도 부호로 방향을 붙인다(SHAP: +는 진입 쪽).
    kind=reg(60분 뒤 예측 비율의 근거, 12-08 E 요청 05): 기여도가 예측 비율을 몇 %p 올리고 내렸는지로."""
    label, unit = feature_ko(name)
    if unit is None or value is None:
        body = label
    else:
        v = f"{value:,.1f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:,.0f}"
        body = f"{label} {v}{unit}"
    if contribution is None or contribution == 0:
        return body
    if kind == "reg":
        return f"{body}(예측 비율 {contribution:+.1f}%p)"
    return f"{body}(진입 점수를 {'높임' if contribution > 0 else '낮춤'})"


def pct(p: float | None) -> str:
    return "없음" if p is None else f"{round(p * 100):d}%"
