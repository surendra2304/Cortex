"""TASK-P11-14 — Cortex GET /api/v1/cortex/risk/report must not 500 on a
fresh service.

Regression: RiskAssessmentFramework.get_report() fell back to a bare
RiskReport() when no report had been generated yet. RiskReport.report_id
is a required dataclass field, so the bare constructor raised
TypeError: RiskReport.__init__() missing 1 required positional argument:
'report_id' — and the endpoint answered HTTP 500 (TP11, #2533 verdict §5;
reproduced live on Server 1, 2026-11-30 ~06:08 IST).

The fix generates the report on demand when _reports is empty, so the
first call returns a real, truthful report instead of raising.
"""

from cortex_api.risk_assessment_framework import RiskAssessmentFramework, RiskReport


def test_get_report_on_fresh_framework_returns_payload():
    """A fresh framework (no report generated yet) must not raise."""
    fw = RiskAssessmentFramework()
    report = fw.get_report()
    assert isinstance(report, dict)
    assert report["total_risks"] == 0
    assert report["total_reports"] == 1  # generated on demand, exactly once
    assert report["trend"] in ("improving", "stable", "declining")
    assert report["top_risks"] == []
    assert report["risks_by_category"] == {}


def test_get_report_after_identify_risk_reflects_counts():
    """Counts in the report must reflect risks identified since boot."""
    fw = RiskAssessmentFramework()
    fw.identify_risk(
        name="vendor outage",
        description="key vendor down",
        category="operational",
        likelihood=0.9,
        impact=0.9,
    )
    report = fw.get_report()
    assert report["total_risks"] == 1
    assert report["critical_risks"] == 1
    assert report["risks_by_category"]["operational"]["count"] == 1
    assert report["top_risks"][0]["name"] == "vendor outage"


def test_get_report_does_not_regenerate_when_report_exists():
    """Once a report exists, get_report must reuse it, not append one."""
    fw = RiskAssessmentFramework()
    fw.generate_report()
    assert fw.get_report()["total_reports"] == 1
    assert fw.get_report()["total_reports"] == 1
    assert len(fw._reports) == 1


def test_bare_risk_report_constructor_requires_report_id():
    """Documents the failure mode: RiskReport() with no args raises."""
    try:
        RiskReport()  # type: ignore[call-arg]
    except TypeError as exc:
        assert "report_id" in str(exc)
    else:
        raise AssertionError("bare RiskReport() unexpectedly succeeded")
