"""Checks on the liquidity stress test and the money market fund look-through."""

import pytest


def test_every_quarter_has_five_scenarios(con):
    rows = con.execute("SELECT QuarterEnd, COUNT(*) FROM FactStressTest GROUP BY ALL").fetchall()
    assert len(rows) == 8 and all(n == 5 for _, n in rows)


def test_path_rebuilds_as_running_sum(con):
    assert con.execute("SELECT COUNT(*) FROM v_stress_path_rebuilt WHERE ABS(Liquidity_CHF - Rebuilt_CHF) > 1").fetchone()[0] == 0


def test_low_point_and_first_breach_rebuild(con):
    n = con.execute("""
        SELECT COUNT(*) FROM v_stress_low_rebuilt l JOIN FactStressTest t USING (QuarterEnd, ScenarioKey)
        WHERE ABS(l.LowPoint_CHF - t.LowPoint_CHF) > 1 OR l.LowPointWeek <> t.LowPointWeek
           OR l.FirstWeekBelowReserve IS DISTINCT FROM t.FirstWeekBelowReserve""").fetchone()[0]
    assert n == 0


def test_base_buffer_ties_to_sources(con):
    assert con.execute("SELECT MAX(ABS(Buffer_CHF - Sources_CHF)) FROM v_stress_buffer_tie_out").fetchone()[0] <= 8


def test_stress_never_adds_liquidity(con):
    """Every stressed source is at most its base amount, and every scenario opens at or below the base case."""
    assert con.execute("SELECT COUNT(*) FROM FactStressBuffer WHERE Stressed_CHF > Amount_CHF + 1").fetchone()[0] == 0
    n = con.execute("""
        SELECT COUNT(*) FROM FactStressTest s JOIN FactStressTest b USING (QuarterEnd)
        WHERE b.ScenarioKey = 'S0' AND s.OpeningLiquidity_CHF > b.OpeningLiquidity_CHF""").fetchone()[0]
    assert n == 0


def test_combined_is_the_worst_scenario(con):
    n = con.execute("""
        SELECT COUNT(*) FROM FactStressTest c JOIN FactStressTest o USING (QuarterEnd)
        WHERE c.ScenarioKey = 'S4' AND o.LowPoint_CHF < c.LowPoint_CHF""").fetchone()[0]
    assert n == 0


def test_failed_bank_is_the_largest_direct_exposure(con):
    n = con.execute("""
        SELECT COUNT(*) FROM FactStressTest t
        JOIN (SELECT QuarterEnd, ARG_MAX(BankKey, DirectRebuilt_CHF) AS Top FROM v_counterparty_rebuilt GROUP BY ALL) x
          USING (QuarterEnd)
        WHERE t.FailedBankKey IS NOT NULL AND t.FailedBankKey <> x.Top""").fetchone()[0]
    assert n == 0


def test_sponsored_funds_survive_a_bank_failure(con):
    """Money market funds are segregated: a failed sponsor does not freeze them."""
    n = con.execute("""
        SELECT COUNT(*) FROM FactStressBuffer
        WHERE ScenarioKey = 'S2' AND Source LIKE '%money market%' AND Stressed_CHF < Amount_CHF""").fetchone()[0]
    assert n == 0


def test_dividend_only_in_march_tests(con):
    rows = con.execute("SELECT DISTINCT MONTH(QuarterEnd) FROM FactStressTest WHERE ScheduledDividend_CHF < 0").fetchall()
    assert {m for (m,) in rows} == {3}


def test_counterparty_parts_rebuild(con):
    d, m, l = con.execute("""
        SELECT MAX(ABS(Direct_CHF - DirectRebuilt_CHF)), MAX(ABS(PositiveMTM_CHF - MTMRebuilt_CHF)),
               MAX(ABS(LookThrough_CHF - LookThroughRebuilt_CHF)) FROM v_counterparty_rebuilt""").fetchone()
    assert d <= 1 and m <= 1 and l <= 1


def test_fund_weights_add_to_one(con):
    lo, hi = con.execute("SELECT MIN(TotalShare), MAX(TotalShare) FROM v_lookthrough_weights").fetchone()
    assert lo == pytest.approx(1, abs=0.001) and hi == pytest.approx(1, abs=0.001)


def test_lookthrough_exposure_ties_to_fund_balances(con):
    n = con.execute("""
        SELECT COUNT(*) FROM (
            SELECT l.QuarterEnd, l.FundKey, SUM(l.Exposure_CHF) AS LT, MAX(p.Bal) AS Bal
            FROM FactMMFLookThrough l
            JOIN (SELECT Date, FundKey, SUM(Balance_CHF) AS Bal FROM FactLiquidityPosition
                  WHERE FundKey IS NOT NULL GROUP BY ALL) p ON p.Date = l.TestDate AND p.FundKey = l.FundKey
            GROUP BY ALL) WHERE ABS(LT - Bal) > 0.001 * Bal""").fetchone()[0]
    assert n == 0


def test_no_non_bank_issuer_over_limit(con):
    assert con.execute("SELECT COUNT(*) FROM v_issuer_concentration WHERE Exposure_CHF > Limit_CHF").fetchone()[0] == 0
