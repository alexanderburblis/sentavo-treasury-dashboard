"""Checks on the FX hedging programme."""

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


@pytest.mark.parametrize("table", ["FactFXHedges"])
def test_banks_are_known(con, table):
    assert con.execute(f"SELECT COUNT(*) FROM {table} ANTI JOIN DimBank USING (BankKey)").fetchone()[0] == 0
