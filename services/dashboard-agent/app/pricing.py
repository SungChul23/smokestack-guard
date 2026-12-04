"""모델 비용 추정(2026-12-04). 활동 로그(agent_ask.cost_usd_est)와 보고 뷰(303)가 같은 단가를 쓴다.

단가는 Claude Haiku 4.5(Bedrock) 값을 기억해 쓴 **추정**이다(USD / 백만 토큰). 실제 청구는 Cost Explorer에서 확인한다.
캐시 쓰기 토큰은 따로 세지 않는다(입력에 들어 있지 않아 조금 적게 나올 수 있다).
"""

PRICE_PER_M = {"input": 1.00, "output": 5.00, "cache_read": 0.10}


def cost_usd_est(tokens_in: int, tokens_out: int, tokens_cache_read: int = 0) -> float:
    p = PRICE_PER_M
    return round((tokens_in * p["input"] + tokens_out * p["output"] + tokens_cache_read * p["cache_read"]) / 1_000_000, 6)
