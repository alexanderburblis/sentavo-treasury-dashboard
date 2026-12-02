"""Checks on the credit facility, the covenant pack and the guarantee register."""

import pandas as pd
import pytest


def test_drawn_balance_ties_to_drawings(con):
    assert con.execute("SELECT COUNT(*) FROM v_drawn_tie_out WHERE Drawn_CHF <> FromDrawings_CHF").fetchone()[0] == 0


def test_covenant_cash_ties_to_liquidity(con):
    assert con.execute("SELECT COUNT(*) FROM v_covenant_cash_tie_out WHERE ABS(Cash_CHF - Liquidity_CHF) > 1").fetchone()[0] == 0


def test_net_interest_rebuilds_from_parts(con):
    assert con.execute("SELECT COUNT(*) FROM v_covenant_interest_tie_out WHERE ABS(LTM_NetInterest_CHF - Rebuilt_CHF) > 5").fetchone()[0] == 0


def test_interest_income_ties_to_treasury_pnl(data_dir):
    """For each test date from Q3 2025 on, LTM interest income equals the actual P&L line."""
    cov = pd.read_csv(data_dir / "FactCovenantTest.csv", parse_dates=["QuarterEnd"])
    pnl = pd.read_csv(data_dir / "FactTreasuryPnL.csv", parse_dates=["Month"])
    inc = pnl[(pnl["Scenario"] == "Actual") & (pnl["Line"] == "Interest income")]
    for _, q in cov[cov["QuarterEnd"] >= "2025-09-30"].iterrows():
        m = inc[(inc["Month"] > q["QuarterEnd"] - pd.DateOffset(months=12)) & (inc["Month"] <= q["QuarterEnd"])]
        assert q["LTM_InterestIncome_CHF"] == pytest.approx(m["Amount_CHF"].sum(), abs=1)


def test_rcf_drawn_in_pack_matches_utilisation(con):
    n = con.execute("""
        SELECT COUNT(*) FROM FactCovenantTest c JOIN FactFacilityUtilisation u ON u.Date = c.TestDate
        WHERE c.RCFDrawn_CHF <> u.Drawn_CHF""").fetchone()[0]
    assert n == 0


def test_utilisation_never_exceeds_commitment(con):
    assert con.execute("SELECT MIN(Available_CHF) FROM FactFacilityUtilisation").fetchone()[0] > 0
    assert con.execute("SELECT MAX(SublimitUsage) FROM FactFacilityUtilisation").fetchone()[0] < 1.0


def test_only_one_quarter_has_tight_headroom(con):
    """Leverage headroom is below 25% in exactly one quarter: the acquisition quarter."""
    rows = con.execute("SELECT QuarterEnd FROM v_covenant_pack WHERE LeverageHeadroom < 0.25").fetchall()
    assert [r[0].isoformat() for r in rows] == ["2026-06-30"]


def test_every_quarter_is_compliant(con):
    assert con.execute("SELECT COUNT(*) FROM v_covenant_pack WHERE Compliance <> 'Compliant'").fetchone()[0] == 0


def test_equity_ratio_dips_in_dividend_quarters(con):
    rows = con.execute("SELECT QuarterEnd, EquityRatio FROM v_covenant_pack ORDER BY QuarterEnd").fetchall()
    for i, (q, ratio) in enumerate(rows):
        if q.month == 6:
            assert ratio < rows[i - 1][1]


def test_guarantee_follow_up_list(con):
    rows = con.execute("SELECT GuaranteeID, DaysToExpiry FROM v_guarantee_actions").fetchall()
    assert [d for _, d in rows] == [12, 26]


def test_guarantee_dates_and_banks(con):
    assert con.execute("SELECT COUNT(*) FROM FactGuarantees WHERE ExpiryDate <= IssueDate").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM FactGuarantees ANTI JOIN DimBank USING (BankKey)").fetchone()[0] == 0
    assert con.execute("SELECT SUM(Share) FROM DimFacilityLender").fetchone()[0] == pytest.approx(1.0)
