from datetime import date

import summarize


class FakeCE:
    def __init__(self):
        self.calls = []

    def get_cost_and_usage(self, **kw):
        self.calls.append(kw)
        return {"ResultsByTime": [{"Groups": [
            {"Keys": ["Amazon Relational Database Service"], "Metrics": {"UnblendedCost": {"Amount": "1.234567891"}}},
            {"Keys": ["Amazon Simple Storage Service"], "Metrics": {"UnblendedCost": {"Amount": "0.05"}}},
            {"Keys": ["AWS Lambda"], "Metrics": {"UnblendedCost": {"Amount": "0"}}},
        ]}]}


def test_services_before_credits_zero_dropped():
    ce = FakeCE()
    rows = summarize.cost_daily(ce, date(2026, 12, 1))
    assert rows == [
        {"cost_date": "2026-12-01", "service": "Amazon Relational Database Service", "cost_usd": 1.234568},
        {"cost_date": "2026-12-01", "service": "Amazon Simple Storage Service", "cost_usd": 0.05},
    ]
    call = ce.calls[0]
    assert call["TimePeriod"] == {"Start": "2026-12-01", "End": "2026-12-02"}
    assert call["Filter"] == {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
    assert call["GroupBy"] == [{"Type": "DIMENSION", "Key": "SERVICE"}]
