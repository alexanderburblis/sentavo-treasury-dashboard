"""
Bank access, new-entity onboarding and the treasury control matrix
===================================================================

Called from generate_data.py last, on its own random stream (SEED + 5), so no
earlier table changes.

Tables
  DimPerson             people with bank access: role, entity, leaving date
  FactSignatory         bank mandates: who may sign on which account, from and to
  FactEBankingUser      eBanking users per bank: rights, active from and to
  FactOnboarding        new-entity onboarding tracker: one row per step, planned and actual dates
  DimControl            the treasury control matrix: area, description, frequency, owner, how it is tested
  FactControlTest       quarterly test result per control, with the number of exceptions

Most controls are tested from the data in the other modules, so the result follows
from the evidence: statement completeness from the statement monitor, signatory
and eBanking access against leaving dates, intercompany and counterparty limits,
the hedge policy corridor and guarantee renewals. A few manual controls
(reconciliations, sign-offs) carry a synthetic sample-test result and are marked so.

Scenarios built into the data
  * A leaver keeps signing rights: M. Brunner, Treasury Manager, left on 31 July 2026.
    The eBanking access was removed on 3 August and most bank mandates on 7 August, but
    the mandates for two accounts at Regional Bank CH were never updated. The Q3 2026 mandate review
    reports two exceptions.
  * Onboarding: Sentavo Nordic AB (Sweden) went live within two days of plan. For
    Sentavo Mexico the bank re-requested KYC documents twice: KYC approval came 76
    days late, the account opened on 17 September, and the statement connection and
    payment test are still open at the end of September.
"""

import numpy as np
import pandas as pd

QUARTERS = pd.date_range("2024-12-31", "2026-09-30", freq="QE")


def build(SEED, DAYS, AS_OF, t):
    rng = np.random.default_rng(SEED + 5)
    accounts, dim_bank = t["DimBankAccount"], t["DimBank"]

    # ------------------------------------------------------------------ people
    people = pd.DataFrame([
        ("P-01", "A. Keller", "Group Treasurer", "SIG-CH01", None),
        ("P-02", "M. Brunner", "Treasury Manager", "SIG-CH01", "2026-07-31"),
        ("P-03", "L. Meier", "Treasury Analyst", "SIG-CH01", None),
        ("P-04", "S. Fontana", "Group CFO", "SIG-CH01", None),
        ("P-05", "J. Weber", "Finance Director DE", "SIG-DE01", None),
        ("P-06", "C. Martin", "Finance Director FR", "SIG-FR01", None),
        ("P-07", "G. Russo", "Finance Manager IT", "SIG-IT01", None),
        ("P-08", "K. Nowak", "Finance Manager PL", "SIG-PL01", None),
        ("P-09", "D. Miller", "Controller US", "SIG-US01", None),
        ("P-10", "W. Tan", "Finance Manager APAC", "SIG-SG01", None),
        ("P-11", "R. Huber", "Finance Manager CH", "SIG-CH02", None),
        ("P-12", "T. Schmid", "Treasury Analyst", "SIG-CH01", "2025-11-28"),
        ("P-13", "N. Frei", "Treasury Analyst", "SIG-CH01", None),
    ], columns=["PersonID", "Name", "Role", "EntityKey", "LeaveDate"])
    people["LeaveDate"] = pd.to_datetime(people["LeaveDate"])
    people["StartDate"] = pd.Timestamp("2022-01-01")
    people.loc[people["PersonID"] == "P-13", "StartDate"] = pd.Timestamp("2025-12-01")   # replaces P-12
    people["Status"] = np.where(people["LeaveDate"].notna() & (people["LeaveDate"] <= AS_OF), "Left", "Employed")

    group_signers = {"P-01": "Single", "P-02": "Joint A", "P-04": "Joint A", "P-12": "Joint B"}
    local = {"SIG-CH02": "P-11", "SIG-DE01": "P-05", "SIG-FR01": "P-06", "SIG-IT01": "P-07",
             "SIG-PL01": "P-08", "SIG-US01": "P-09", "SIG-SG01": "P-10"}
    sig = []
    for _, a in accounts.iterrows():
        for p, right in group_signers.items():
            if p == "P-02" and a["BankKey"] not in ("B05", "B01", "B04"):
                continue
            sig.append((a["AccountID"], p, right, pd.Timestamp("2023-07-01"), pd.NaT))
        if a["EntityKey"] in local:
            sig.append((a["AccountID"], local[a["EntityKey"]], "Joint B", pd.Timestamp("2023-07-01"), pd.NaT))
    sig = pd.DataFrame(sig, columns=["AccountID", "PersonID", "SigningRight", "ValidFrom", "ValidTo"])
    # T. Schmid left on 28 Nov 2025: mandates updated on 4 December, replaced by N. Frei
    sch = sig["PersonID"] == "P-12"
    repl = sig[sch].assign(PersonID="P-13", ValidFrom=pd.Timestamp("2025-12-04"))
    sig.loc[sch, "ValidTo"] = pd.Timestamp("2025-12-04")
    sig = pd.concat([sig, repl], ignore_index=True)
    # M. Brunner left on 31 July 2026: mandates updated everywhere except two accounts at Regional Bank CH
    br = sig["PersonID"] == "P-02"
    b05 = sig["AccountID"].map(accounts.set_index("AccountID")["BankKey"]) == "B05"
    keep = sig.index[br & b05][:2]
    sig.loc[br & ~sig.index.isin(keep), "ValidTo"] = pd.Timestamp("2026-08-07")
    sig = sig.sort_values(["AccountID", "PersonID", "ValidFrom"]).reset_index(drop=True)
    sig.insert(0, "MandateLineID", [f"SM-{i + 1:04d}" for i in range(len(sig))])

    # ------------------------------------------------------------------ eBanking users
    eb = []
    banks = sorted(accounts["BankKey"].unique())
    for b in banks:
        for p, rights in (("P-01", "Approve"), ("P-02", "Approve"), ("P-03", "Create"), ("P-12", "Create"),
                          ("P-13", "Create"), ("P-04", "Approve")):
            frm, to = pd.Timestamp("2023-07-01"), pd.NaT
            if p == "P-12":
                to = pd.Timestamp("2025-12-02")
            if p == "P-13":
                frm = pd.Timestamp("2025-12-03")
            if p == "P-02":
                to = pd.Timestamp("2026-08-03")
            eb.append((b, p, rights, frm, to))
        for ent, p in local.items():
            if ent in set(accounts.loc[accounts["BankKey"] == b, "EntityKey"]):
                eb.append((b, p, "Create", pd.Timestamp("2023-07-01"), pd.NaT))
    eb = pd.DataFrame(eb, columns=["BankKey", "PersonID", "Rights", "ActiveFrom", "ActiveTo"])
    eb.insert(0, "UserID", [f"EB-{i + 1:03d}" for i in range(len(eb))])

    # ------------------------------------------------------------------ onboarding tracker
    steps = ["Bank selected", "Account opening request sent", "KYC documents submitted", "KYC approved",
             "Account opened", "Signatories registered", "eBanking users set up",
             "Statements connected to TMS (camt.053)", "Payment test completed"]
    plan_days = [0, 5, 15, 35, 45, 50, 55, 65, 70]
    onb = []
    for ent, name, cc, ccy, bank, start in (("SIG-SE01", "Sentavo Nordic AB", "SE", "SEK", "B03", "2026-03-02"),
                                            ("SIG-MX01", "Sentavo México S.A. de C.V.", "MX", "MXN", "B02", "2026-05-18")):
        s0 = pd.Timestamp(start)
        delay = 0
        for k, (step, pdays) in enumerate(zip(steps, plan_days)):
            planned = s0 + pd.Timedelta(days=pdays)
            if ent == "SIG-MX01" and step == "KYC approved":
                delay = 75                                           # documents re-requested twice
            actual = planned + pd.Timedelta(days=delay + int(rng.integers(0, 3)) * (k > 0))
            note = ""
            if ent == "SIG-MX01" and step == "KYC documents submitted":
                note = "Bank re-requested the register extract and UBO declaration twice"
            if actual > AS_OF:
                actual, status = pd.NaT, "Open"
            else:
                status = "Done"
            onb.append((ent, name, cc, ccy, bank, k + 1, step, planned, actual, status, note))
    onb = pd.DataFrame(onb, columns=["NewEntityKey", "NewEntityName", "Country", "Currency", "BankKey", "StepNo",
                                     "Step", "PlannedDate", "ActualDate", "Status", "Note"])
    onb["DaysLate"] = np.where(onb["ActualDate"].notna(), (onb["ActualDate"] - onb["PlannedDate"]).dt.days,
                               np.maximum((AS_OF - onb["PlannedDate"]).dt.days, 0))
    onb["Owner"] = np.where(onb["StepNo"] <= 5, "Group Treasury", "Treasury Systems")

    # ------------------------------------------------------------------ control matrix
    controls = pd.DataFrame([
        ("TC-01", "Cash & banks", "End-of-day statements are received for every bank account; gaps of three or more days are escalated", "Daily", "Treasury Analyst", "Yes", "Completeness", "Data"),
        ("TC-02", "Cash & banks", "The daily cash position is reviewed and signed off by 09:00", "Daily", "Treasury Manager", "No", "Existence", "Sample"),
        ("TC-03", "Cash & banks", "Bank accounts are reconciled to the general ledger each month and reviewed", "Monthly", "Group Accounting", "Yes", "Existence", "Sample"),
        ("TC-04", "Payments", "No eBanking user can both create and approve payments at the same bank", "Quarterly", "Treasury Manager", "Yes", "Authorisation", "Data"),
        ("TC-05", "Bank access", "Bank mandates are checked against HR leavers each quarter; leavers are removed within 10 business days", "Quarterly", "Group Treasurer", "Yes", "Authorisation", "Data"),
        ("TC-06", "Bank access", "eBanking access of leavers is removed within 5 business days", "Quarterly", "Treasury Manager", "Yes", "Authorisation", "Data"),
        ("TC-07", "Intercompany", "Intercompany pool positions stay within approved limits; breaches are escalated", "Daily", "Treasury Analyst", "No", "Valuation", "Data"),
        ("TC-08", "FX", "FX hedge cover stays within the policy corridor at each month-end", "Monthly", "Treasury Manager", "No", "Presentation", "Data"),
        ("TC-09", "Debt & guarantees", "Guarantees expiring within 30 days have a renewal or release request", "Monthly", "Treasury Analyst", "No", "Completeness", "Data"),
        ("TC-10", "Debt & guarantees", "The covenant calculation is reviewed and tied to source before submission", "Quarterly", "Group Treasurer", "Yes", "Accuracy", "Sample"),
        ("TC-11", "Bank access", "New bank accounts are opened only with Group Treasury approval", "Per event", "Group Treasurer", "Yes", "Authorisation", "Sample"),
        ("TC-12", "Counterparty", "Bank exposure stays within counterparty limits; breaches are escalated", "Daily", "Treasury Analyst", "No", "Valuation", "Data"),
    ], columns=["ControlID", "Area", "Description", "Frequency", "Owner", "KeyControl", "Assertion", "TestBasis"])

    def bdays_after(d, n):
        return d + pd.offsets.BDay(n)

    res = []
    prev = pd.Timestamp("2024-09-30")
    st = t["FactStatementArrival"].sort_values(["AccountID", "StatementDate"])
    cov = t["FactHedgeCoverage"]
    icb = t["FactICBalance"].merge(t["DimPoolAccount"][["PoolAccountID", "ICBorrowingLimit_LC"]], on="PoolAccountID")
    pos = t["FactLiquidityPosition"]
    exp = (pos[pos["CounterpartyType"] == "Bank"].groupby(["Date", "BankKey"])["Balance_CHF"].sum()
           .reset_index().merge(dim_bank[["BankKey", "CounterpartyLimit_CHF"]], on="BankKey"))
    guar = t["FactGuarantees"]
    for q in QUARTERS:
        inq = lambda s: (s > prev) & (s <= q)
        ex = {}
        # TC-01: runs of 3+ late statements starting in the quarter
        n = 0
        for _, g in st.groupby("AccountID"):
            late = (g["Status"] != "On time").values
            dates = g["StatementDate"].values
            run = 0
            for i, l in enumerate(late):
                run = run + 1 if l else 0
                if run == 3 and inq(pd.Timestamp(dates[i - 2])):
                    n += 1
        ex["TC-01"] = n
        # TC-04: users who can create and approve at the same bank on the quarter-end
        act = eb[(eb["ActiveFrom"] <= q) & (eb["ActiveTo"].isna() | (eb["ActiveTo"] > q))]
        both = act.groupby(["BankKey", "PersonID"])["Rights"].nunique()
        ex["TC-04"] = int((both > 1).sum())
        # TC-05: mandate lines of leavers still valid more than 10 business days after leaving, at quarter-end
        m = sig.merge(people[["PersonID", "LeaveDate"]], on="PersonID")
        m = m[m["LeaveDate"].notna() & (m["LeaveDate"] <= q)]
        late_m = m[(m["ValidTo"].isna() | (m["ValidTo"] > m["LeaveDate"].map(lambda d: bdays_after(d, 10))))
                   & (q > m["LeaveDate"].map(lambda d: bdays_after(d, 10)))]
        ex["TC-05"] = len(late_m)
        # TC-06: eBanking users of leavers active more than 5 business days after leaving
        e = eb.merge(people[["PersonID", "LeaveDate"]], on="PersonID")
        e = e[e["LeaveDate"].notna() & (e["LeaveDate"] <= q)]
        ex["TC-06"] = int(((e["ActiveTo"].isna() | (e["ActiveTo"] > e["LeaveDate"].map(lambda d: bdays_after(d, 5))))
                           & (q > e["LeaveDate"].map(lambda d: bdays_after(d, 5)))).sum())
        # TC-07: participants over their borrowing limit on any day in the quarter
        x = icb[inq(icb["Date"]) & (icb["ICBalance_LC"] < -icb["ICBorrowingLimit_LC"])]
        ex["TC-07"] = x["PoolAccountID"].nunique()
        # TC-08: month-end currency and horizon buckets outside the corridor
        c = cov[inq(cov["SnapshotDate"])].copy()
        c["aE"], c["aH"] = c["Exposure_CHF"].abs(), c["Hedged_CHF"].abs()
        b = c.groupby(["SnapshotDate", "Currency", "HorizonBucket"]).agg(aE=("aE", "sum"), aH=("aH", "sum"),
                                                                         mn=("MinRatio", "first"), mx=("MaxRatio", "first"))
        r = b["aH"] / b["aE"]
        ex["TC-08"] = int(((r < b["mn"]) | (r > b["mx"])).sum())
        # TC-09: guarantees live at quarter-end, expiring within 30 days, without a renewal request
        gq = guar[(guar["IssueDate"] <= q) & (guar["ExpiryDate"] > q) & (guar["ExpiryDate"] <= q + pd.Timedelta(days=30))]
        ex["TC-09"] = int((gq["RenewalRequested"] == "No").sum()) if q == QUARTERS[-1] else 0
        # TC-12: business days on which any bank was above its counterparty limit
        y = exp[inq(exp["Date"]) & (exp["Balance_CHF"] > exp["CounterpartyLimit_CHF"])]
        ex["TC-12"] = y["Date"].nunique()
        # sample-tested controls: synthetic results, one exception in Q1 2025 on reconciliations
        for cid in ("TC-02", "TC-03", "TC-10", "TC-11"):
            ex[cid] = 1 if (cid == "TC-03" and q == pd.Timestamp("2025-03-31")) else 0
        for cid, n in ex.items():
            res.append((cid, q, n))
        prev = q
    tests = pd.DataFrame(res, columns=["ControlID", "QuarterEnd", "Exceptions"])
    tests["Result"] = np.where(tests["Exceptions"] == 0, "Effective", "Exception")
    tests = tests.merge(controls[["ControlID", "TestBasis"]], on="ControlID")
    tests["RemediationDue"] = np.where(tests["Exceptions"] > 0, tests["QuarterEnd"] + pd.Timedelta(days=30), pd.NaT)
    tests["RemediationDue"] = pd.to_datetime(tests["RemediationDue"])
    tests = tests.sort_values(["QuarterEnd", "ControlID"]).reset_index(drop=True)

    return {"DimPerson": people, "FactSignatory": sig, "FactEBankingUser": eb, "FactOnboarding": onb,
            "DimControl": controls, "FactControlTest": tests}
