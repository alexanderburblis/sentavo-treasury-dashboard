"""
Cash pool, intercompany balances and the bank statement monitor
================================================================

Called from generate_data.py after every other table is built, on its own
random stream (SEED + 4), so no earlier table changes.

The cash pool has its own accounts and flows. It shows how the pool works
(sweeps, intercompany positions, intercompany interest); it does not feed the
liquidity table. The statement monitor covers the accounts in the liquidity
table and the pool accounts.

Tables
  DimPoolAccount      pool accounts: header or participant, bank, currency, intercompany limit
  FactPoolSweeps      daily per participant: opening balance, operating flow, sweep to the header
  FactICBalance       daily intercompany position of each participant against the header
  FactICInterest      monthly intercompany interest at benchmark plus an arm's-length spread
  DimBankAccount      every account the statement monitor expects a statement for
  FactStatementArrival  daily end-of-day statement (camt.053) arrival per account
  FactReportedPosition  daily cash at 07:00 from the statements received, against the actual balance

Sign convention: a positive intercompany balance means the participant has lent
to the header (cash swept up); negative means it has borrowed from the pool.

Scenarios built into the data
  * France borrows from the pool: from January 2026 SIG-FR01's operating flows are
    negative and its intercompany balance falls past its EUR 15m borrowing limit.
  * Missing statements: Regional Bank PL sends no end-of-day statements for
    22 to 25 September 2026 (four business days); they arrive together on the
    morning of 28 September. Until then the 07:00 position for its accounts uses
    the last balance received.
"""

import numpy as np
import pandas as pd


def build(SEED, DAYS, START, END, AS_OF, fx, BENCH, acct_pos):
    rng = np.random.default_rng(SEED + 4)
    CAL = pd.date_range(START, END, freq="D")
    fxc = {c: s.reindex(CAL).ffill() for c, s in fx.items()}
    bench = {c: s.reindex(CAL).ffill() for c, s in BENCH.items()}

    # ------------------------------------------------------------------ pool accounts
    pool = pd.DataFrame([
        ("PA-EUR-H", "SIG-CH01", "B04", "EUR", "EUR pool, Core Bank 4", "Header", None),
        ("PA-EUR-DE", "SIG-DE01", "B04", "EUR", "EUR pool, Core Bank 4", "Participant", 20e6),
        ("PA-EUR-FR", "SIG-FR01", "B04", "EUR", "EUR pool, Core Bank 4", "Participant", 15e6),
        ("PA-EUR-IT", "SIG-IT01", "B04", "EUR", "EUR pool, Core Bank 4", "Participant", 10e6),
        ("PA-CHF-H", "SIG-CH01", "B01", "CHF", "CHF pool, Core Bank 1", "Header", None),
        ("PA-CHF-CH", "SIG-CH02", "B01", "CHF", "CHF pool, Core Bank 1", "Participant", 20e6),
    ], columns=["PoolAccountID", "EntityKey", "BankKey", "Currency", "Pool", "Role", "ICBorrowingLimit_LC"])
    pool["TargetBalance_LC"] = 0.0
    # intercompany position carried in from before the dataset starts
    pool["OpeningICBalance_LC"] = pool["PoolAccountID"].map(
        {"PA-EUR-DE": 5e6, "PA-EUR-FR": 2e6, "PA-EUR-IT": 4e6, "PA-CHF-CH": 6e6})

    # Each participant's intercompany position follows a planned path (its trading cash flow) plus
    # day-to-day noise that mean-reverts, and dips at each month-end for payroll and supplier runs.
    # The daily operating flow is the change in that position: everything above zero is swept up.
    t = (DAYS - DAYS[0]).days.values / (DAYS[-1] - DAYS[0]).days
    turn = (DAYS - pd.Timestamp("2026-01-01")).days.values / (DAYS[-1] - pd.Timestamp("2026-01-01")).days
    path = {"PA-EUR-DE": 5e6 + 20e6 * t,
            "PA-EUR-FR": np.where(turn < 0, 2e6, 2e6 - 24e6 * np.clip(turn, 0, 1)),  # scenario: France borrows
            "PA-EUR-IT": np.full(len(DAYS), 4e6),
            "PA-CHF-CH": 6e6 + 2e6 * t}
    noise = {"PA-EUR-DE": 1.2e6, "PA-EUR-FR": 0.7e6, "PA-EUR-IT": 0.5e6, "PA-CHF-CH": 1.0e6}
    month_end = (pd.Series(DAYS).groupby([DAYS.year, DAYS.month]).transform("max").values == DAYS.values)
    sweeps, ic = [], []
    for acc in path:
        a = pool.set_index("PoolAccountID").loc[acc]
        dev = np.zeros(len(DAYS))
        for i in range(1, len(DAYS)):
            dev[i] = 0.85 * dev[i - 1] + rng.normal(0, noise[acc])
        icb = np.round(path[acc] + dev - np.where(month_end, 2.5 * noise[acc], 0), -2)
        flows = np.diff(np.concatenate([[a["OpeningICBalance_LC"]], icb]))
        sweeps.append(pd.DataFrame({"Date": DAYS, "PoolAccountID": acc, "EntityKey": a["EntityKey"],
                                    "Currency": a["Currency"], "OpeningBalance_LC": 0.0,
                                    "OperatingFlow_LC": flows, "PreSweepBalance_LC": flows,
                                    "Sweep_LC": flows, "ClosingBalance_LC": 0.0}))
        rate = np.array([fxc[a["Currency"]][d] for d in DAYS])
        ic.append(pd.DataFrame({"Date": DAYS, "EntityKey": a["EntityKey"], "PoolAccountID": acc,
                                "Currency": a["Currency"], "ICBalance_LC": np.round(icb, 2),
                                "ICBalance_CHF": np.round(icb * rate, 0)}))
    sweeps = pd.concat(sweeps, ignore_index=True)
    ic = pd.concat(ic, ignore_index=True)
    # ------------------------------------------------------------------ IC interest (monthly, ACT/360)
    SPREAD_DEPOSIT, SPREAD_LOAN = 0.10, 0.60      # % p.a. over the benchmark, floored at zero
    parts = []
    for (acc, ent, ccy), g in ic.groupby(["PoolAccountID", "EntityKey", "Currency"]):
        s_ = g.set_index("Date")["ICBalance_LC"].reindex(CAL).ffill()   # weekends carry Friday's balance
        parts.append(pd.DataFrame({"PoolAccountID": acc, "EntityKey": ent, "Currency": ccy,
                                   "Date": CAL, "ICBalance_LC": s_.values}))
    ic_cal = pd.concat(parts, ignore_index=True)
    b = np.array([bench[c][d] for c, d in zip(ic_cal["Currency"], ic_cal["Date"])])
    spread = np.where(ic_cal["ICBalance_LC"] >= 0, SPREAD_DEPOSIT, SPREAD_LOAN)
    ic_cal["Rate_pct"] = np.maximum(b + spread, 0)
    ic_cal["Interest_LC"] = ic_cal["ICBalance_LC"] * ic_cal["Rate_pct"] / 100 / 360
    ic_cal["Month"] = ic_cal["Date"].dt.to_period("M").dt.to_timestamp()
    ic_cal["Rate_CHF"] = [fxc[c][d] for c, d in zip(ic_cal["Currency"], ic_cal["Date"])]
    ic_cal["Interest_CHF"] = ic_cal["Interest_LC"] * ic_cal["Rate_CHF"]
    ici = (ic_cal.groupby(["Month", "PoolAccountID", "EntityKey", "Currency"])
           .agg(AvgICBalance_LC=("ICBalance_LC", "mean"), AvgRate_pct=("Rate_pct", "mean"),
                Interest_LC=("Interest_LC", "sum"), Interest_CHF=("Interest_CHF", "sum")).reset_index())
    ici["Direction"] = np.where(ici["Interest_LC"] >= 0, "Received by participant", "Paid by participant")
    for c in ("AvgICBalance_LC", "Interest_LC", "Interest_CHF"):
        ici[c] = ici[c].round(2)
    ici["AvgRate_pct"] = ici["AvgRate_pct"].round(4)

    # ------------------------------------------------------------------ statement monitor
    acc_keys = (acct_pos[["EntityKey", "BankKey", "Currency", "Instrument"]].drop_duplicates()
                .sort_values(["BankKey", "EntityKey", "Currency", "Instrument"]).reset_index(drop=True))
    acc_keys["AccountID"] = [f"AC-{i + 1:03d}" for i in range(len(acc_keys))]
    pool_keys = pool.assign(Instrument="Pool account", AccountID=pool["PoolAccountID"])
    accounts = pd.concat([acc_keys, pool_keys[acc_keys.columns]], ignore_index=True)
    accounts["Channel"] = np.where(accounts["BankKey"].isin(["B06", "B07"]), "eBanking download", "Host-to-host")
    accounts["ExpectedBy"] = "07:00"

    late_p = {"B01": 0.003, "B02": 0.005, "B03": 0.02, "B04": 0.005, "B05": 0.003, "B06": 0.04, "B07": 0.02}
    out_start, out_end = pd.Timestamp("2026-09-22"), pd.Timestamp("2026-09-25")
    catch_up = pd.Timestamp("2026-09-28")
    rows = []
    for _, a in accounts.iterrows():
        for d in DAYS:
            stmt_for = d                                         # statement for business day d
            nxt = DAYS[DAYS > d][0] if d < DAYS[-1] else d + pd.offsets.BDay(1)
            if a["BankKey"] == "B06" and out_start <= d <= out_end:
                arrived = catch_up + pd.Timedelta(hours=9, minutes=40)
            elif rng.random() < late_p[a["BankKey"]]:
                arrived = nxt + pd.Timedelta(hours=7, minutes=int(rng.integers(15, 240)))
            else:
                arrived = nxt + pd.Timedelta(hours=5, minutes=int(rng.integers(0, 110)))
            rows.append((a["AccountID"], a["BankKey"], stmt_for, nxt, arrived))
    st = pd.DataFrame(rows, columns=["AccountID", "BankKey", "StatementDate", "ExpectedDate", "ArrivedAt"])
    st["DueAt"] = st["ExpectedDate"] + pd.Timedelta(hours=7)
    st["MinutesLate"] = ((st["ArrivedAt"] - st["DueAt"]).dt.total_seconds() / 60).clip(lower=0).round(0)
    st["Status"] = np.select([st["MinutesLate"] == 0, st["ArrivedAt"].dt.normalize() == st["ExpectedDate"]],
                             ["On time", "Late, same day"], "Missing at 07:00, next days")
    st = st[st["ExpectedDate"] <= AS_OF + pd.offsets.BDay(1)].reset_index(drop=True)

    # ------------------------------------------------------------------ reported 07:00 position vs actual (liquidity-table accounts)
    bal = acct_pos.merge(acc_keys, on=["EntityKey", "BankKey", "Currency", "Instrument"])[
        ["Date", "AccountID", "BankKey", "Currency", "Balance_LC"]]
    st_known = st.merge(bal, left_on=["AccountID", "StatementDate"], right_on=["AccountID", "Date"],
                        suffixes=("", "_b"))[["AccountID", "StatementDate", "ArrivedAt", "Balance_LC", "Currency"]]
    rep_rows = []
    for acc, g in st_known.groupby("AccountID"):
        g = g.sort_values("StatementDate")
        sd, at = g["StatementDate"].values, g["ArrivedAt"].values
        bal_lc, ccy = g["Balance_LC"].values, g["Currency"].iloc[0]
        for i, d in enumerate(DAYS[1:], start=1):
            prev = DAYS[i - 1]                                   # treasury wants yesterday's closing balance
            known = (at <= np.datetime64(d + pd.Timedelta(hours=7))) & (sd <= np.datetime64(prev))
            if not known.any():
                continue
            j = np.flatnonzero(known)[-1]
            r = float(fxc[ccy][prev])
            rep_rows.append((d, acc, pd.Timestamp(sd[j]), bal_lc[j] * r, bal_lc[i - 1] * r))
    rep = pd.DataFrame(rep_rows, columns=["PositionDate", "AccountID", "BalanceAsOf", "Reported_CHF", "Actual_CHF"])
    rep["Reported_CHF"], rep["Actual_CHF"] = rep["Reported_CHF"].round(0), rep["Actual_CHF"].round(0)
    prev_day = dict(zip(DAYS[1:], DAYS[:-1]))
    rep["Stale"] = rep["BalanceAsOf"] < rep["PositionDate"].map(prev_day)
    rep = rep.merge(accounts[["AccountID", "BankKey", "EntityKey"]], on="AccountID")

    st = st.drop(columns=["ExpectedDate"])
    return {"DimPoolAccount": pool, "FactPoolSweeps": sweeps, "FactICBalance": ic, "FactICInterest": ici,
            "DimBankAccount": accounts, "FactStatementArrival": st, "FactReportedPosition": rep}
