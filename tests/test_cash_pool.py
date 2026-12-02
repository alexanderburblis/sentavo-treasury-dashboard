"""Checks on the cash pool, intercompany positions and the bank statement monitor."""

import pandas as pd
import pytest


def test_ic_balance_ties_to_sweeps(con):
    assert con.execute("SELECT COUNT(*) FROM v_ic_tie_out WHERE ABS(ICBalance_LC - FromSweeps_LC) > 0.5").fetchone()[0] == 0


def test_participant_accounts_are_zero_after_the_sweep(data_dir):
    sw = pd.read_csv(data_dir / "FactPoolSweeps.csv")
    assert (sw["ClosingBalance_LC"] == 0).all()
    assert (sw["Sweep_LC"] == sw["PreSweepBalance_LC"]).all()


def test_only_france_breaches_its_limit(con):
    rows = {r[0] for r in con.execute("SELECT PoolAccountID FROM v_ic_limit_breaches").fetchall()}
    assert rows == {"PA-EUR-FR"}
    status = dict(con.execute("SELECT PoolAccountID, Status FROM v_ic_position").fetchall())
    assert status["PA-EUR-FR"] == "Over borrowing limit"
    assert all(v != "Over borrowing limit" for k, v in status.items() if k != "PA-EUR-FR")


def test_ic_interest_follows_the_sign_of_the_balance(data_dir):
    """A lender to the pool receives interest, a borrower pays it."""
    ii = pd.read_csv(data_dir / "FactICInterest.csv")
    assert ((ii["AvgICBalance_LC"] > 1e5) <= (ii["Interest_LC"] > 0)).all()
    assert ((ii["AvgICBalance_LC"] < -1e5) <= (ii["Interest_LC"] < 0)).all()


def test_pool_header_mirrors_participants(con):
    """The header's net position equals the sum of the participants' positions in each pool, every day."""
    n = con.execute("""
        SELECT COUNT(*) FROM v_pool_header_daily h
        JOIN (SELECT Date, Currency, SUM(ICBalance_LC) AS s FROM FactICBalance GROUP BY ALL) x USING (Date, Currency)
        WHERE ABS(h.NetFromParticipants_LC - x.s) > 0.5""").fetchone()[0]
    assert n == 0


def test_the_only_outage_is_regional_bank_pl(con):
    rows = con.execute("SELECT BankKey, FirstStatement, LastStatement, StatementsLate FROM v_statement_outages").fetchall()
    assert [(b, f.isoformat(), l.isoformat(), n) for b, f, l, n in rows] == [("B06", "2026-09-22", "2026-09-25", 4)]


def test_reported_equals_actual_when_balance_is_current(data_dir):
    rep = pd.read_csv(data_dir / "FactReportedPosition.csv")
    fresh = rep[~rep["Stale"]]
    assert (fresh["Reported_CHF"] == fresh["Actual_CHF"]).all()


def test_stale_balance_was_the_latest_received(data_dir):
    """For a stale line, the statement used had arrived by 07:00 and the next one had not."""
    rep = pd.read_csv(data_dir / "FactReportedPosition.csv", parse_dates=["PositionDate", "BalanceAsOf"])
    st = pd.read_csv(data_dir / "FactStatementArrival.csv", parse_dates=["StatementDate", "ArrivedAt"])
    st = st.set_index(["AccountID", "StatementDate"])["ArrivedAt"]
    for _, x in rep[rep["Stale"]].iterrows():
        cutoff = x["PositionDate"] + pd.Timedelta(hours=7)
        assert st[(x["AccountID"], x["BalanceAsOf"])] <= cutoff
        later = st.loc[x["AccountID"]]
        later = later[(later.index > x["BalanceAsOf"]) & (later.index < x["PositionDate"])]
        assert (later > cutoff).all()


def test_every_account_is_known(con):
    for t in ("FactStatementArrival", "FactReportedPosition"):
        assert con.execute(f"SELECT COUNT(*) FROM {t} ANTI JOIN DimBankAccount USING (AccountID)").fetchone()[0] == 0
