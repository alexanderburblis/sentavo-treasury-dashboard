"""Checks on bank access, onboarding and the treasury control matrix."""

import pandas as pd


def test_data_tested_controls_match_the_evidence(con):
    """Signatory, intercompany, counterparty and statement controls: the result follows from the data."""
    diff = con.execute("""
        SELECT COUNT(*) FROM v_control_evidence e JOIN FactControlTest t USING (ControlID, QuarterEnd)
        WHERE e.Exceptions <> t.Exceptions""").fetchone()[0]
    assert diff == 0
    assert con.execute("SELECT COUNT(DISTINCT ControlID) FROM v_control_evidence").fetchone()[0] == 4


def test_counterparty_control_matches_the_breach_days(con):
    days = con.execute("SELECT SUM(BusinessDaysOver) FROM v_limit_breach_episodes").fetchone()[0]
    assert con.execute("SELECT SUM(Exceptions) FROM FactControlTest WHERE ControlID = 'TC-12'").fetchone()[0] == days


def test_the_leaver_is_the_only_open_mandate_issue(con):
    rows = con.execute("SELECT DISTINCT PersonID, BankKey FROM v_leaver_mandates").fetchall()
    assert rows == [("P-02", "B05")]


def test_ebanking_removed_within_five_business_days(data_dir):
    ppl = pd.read_csv(data_dir / "DimPerson.csv", parse_dates=["LeaveDate"]).dropna(subset=["LeaveDate"])
    eb = pd.read_csv(data_dir / "FactEBankingUser.csv", parse_dates=["ActiveTo"])
    for _, p in ppl.iterrows():
        last = eb.loc[eb["PersonID"] == p["PersonID"], "ActiveTo"]
        assert last.notna().all() and (last <= p["LeaveDate"] + pd.offsets.BDay(5)).all()


def test_result_follows_exceptions(data_dir):
    t = pd.read_csv(data_dir / "FactControlTest.csv")
    assert ((t["Exceptions"] > 0) == (t["Result"] == "Exception")).all()
    assert (t["RemediationDue"].notna() == (t["Exceptions"] > 0)).all()


def test_every_control_tested_every_quarter(con):
    rows = con.execute("SELECT COUNT(*), COUNT(DISTINCT ControlID), COUNT(DISTINCT QuarterEnd) FROM FactControlTest").fetchone()
    assert rows == (96, 12, 8)


def test_onboarding_steps_in_order(data_dir):
    o = pd.read_csv(data_dir / "FactOnboarding.csv", parse_dates=["PlannedDate", "ActualDate"])
    for _, g in o.groupby("NewEntityKey"):
        done = g.dropna(subset=["ActualDate"]).sort_values("StepNo")
        assert done["ActualDate"].is_monotonic_increasing
        assert (g.sort_values("StepNo")["Status"].tolist() ==
                sorted(g["Status"].tolist(), key=lambda s: s != "Done"))
