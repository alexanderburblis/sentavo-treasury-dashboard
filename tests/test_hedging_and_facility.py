"""Checks on the FX hedging programme, the credit facility and the covenant tests."""

import pandas as pd
import pytest


def test_coverage_ties_to_hedge_book(con):
    assert con.execute("SELECT COUNT(*) FROM v_hedge_cover_tie_out WHERE ABS(Hedged_LC - FromDeals_LC) > 1").fetchone()[0] == 0


def test_breaches_are_exactly_the_two_scenarios(con):
    rows = set(con.execute("SELECT Currency, PolicyStatus, SnapshotDate FROM v_hedge_policy_breaches").fetchall())
    assert {(c, s) for c, s, _ in rows} == {("USD", "Under-hedged"), ("EUR", "Over-hedged")}
    usd = sorted({d.isoformat() for c, _, d in rows if c == "USD"})
    eur = sorted({d.isoformat() for c, _, d in rows if c == "EUR"})
    assert usd == ["2026-03-31", "2026-04-30"] and eur == ["2025-11-28", "2025-12-31"]


def test_cover_inside_corridor_today(con):
    out = con.execute("""
        SELECT COUNT(*) FROM v_hedge_cover_group
        WHERE SnapshotDate = (SELECT MAX(SnapshotDate) FROM v_hedge_cover_group)
          AND (HedgeRatio < MinRatio OR HedgeRatio > MaxRatio)""").fetchone()[0]
    assert out == 0


def test_hedge_direction_follows_exposure(data_dir):
    h = pd.read_csv(data_dir / "FactFXHedges.csv")
    fwd = h[h["DealType"] == "Forward"]
    assert (fwd.loc[fwd["Currency"] == "PLN", "Notional_LC"] < 0).all()      # short PLN: buy forward
    assert (fwd.loc[fwd["Currency"] != "PLN", "Notional_LC"] > 0).all()      # long the rest: sell forward
    assert (h["MaturityDate"] > h["TradeDate"]).all()


def test_carry_sign_follows_rate_differential(con):
    """Selling a higher-yielding currency forward against CHF costs carry, buying PLN earns it."""
    rows = dict(con.execute("SELECT Currency, SUM(ForwardPoints_CHF) FROM v_hedge_carry GROUP BY 1").fetchall())
    assert rows["USD"] < 0 and rows["EUR"] < 0 and rows["GBP"] < 0 and rows["PLN"] > 0


def test_hedges_reduce_sensitivity(con):
    un, he = con.execute("""
        SELECT SUM(Impact10pctUnhedged_CHF), SUM(Impact10pctHedged_CHF) FROM v_hedge_sensitivity
        WHERE SnapshotDate = (SELECT MAX(SnapshotDate) FROM v_hedge_sensitivity)""").fetchone()
    assert 0 < he < un * 0.5


def test_valuation_only_live_hedges(con):
    n = con.execute("""
        SELECT COUNT(*) FROM FactHedgeValuation v JOIN FactFXHedges h USING (HedgeID)
        WHERE v.SnapshotDate < h.TradeDate OR v.SnapshotDate >= h.MaturityDate""").fetchone()[0]
    assert n == 0


def test_covenant_cash_ties_to_liquidity(con):
    assert con.execute("SELECT COUNT(*) FROM v_covenant_cash_tie_out WHERE ABS(Cash_CHF - Liquidity_CHF) > 1").fetchone()[0] == 0


def test_covenants_pass_every_quarter(con):
    fails = con.execute("SELECT COUNT(*) FROM v_covenant_headroom WHERE LeverageHeadroom < 0 OR EquityRatioHeadroom < 0").fetchone()[0]
    assert fails == 0


def test_equity_ratio_dips_in_dividend_quarters(con):
    rows = con.execute("SELECT QuarterEnd, EquityRatio FROM v_covenant_headroom ORDER BY QuarterEnd").fetchall()
    for i, (q, ratio) in enumerate(rows):
        if q.month == 6:
            assert ratio < rows[i - 1][1]


def test_guarantees_within_sublimit(con):
    assert con.execute("SELECT MAX(SublimitUsage) FROM v_guarantee_usage").fetchone()[0] < 1.0


@pytest.mark.parametrize("table", ["FactFXHedges", "FactGuarantees"])
def test_banks_are_known(con, table):
    assert con.execute(f"SELECT COUNT(*) FROM {table} ANTI JOIN DimBank USING (BankKey)").fetchone()[0] == 0
