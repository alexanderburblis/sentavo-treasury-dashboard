"""
Revolving credit facility, bank guarantees and the quarterly covenant pack
==========================================================================

Called from generate_data.py after every other table is built, on its own
random stream (SEED + 3), so no earlier table changes.

Tables
  DimFacility              the facility: commitment, guarantee sublimit, pricing, covenant levels
  DimFacilityLender        each lender's share of the commitment
  FactFacilityDrawings     loans drawn under the facility, one row per interest period
  FactFacilityUtilisation  daily: drawn, guarantees, available headroom
  FactGuarantees           guarantee register: issue, expiry, beneficiary, renewal request
  FactCovenantTest         quarterly covenant pack: net leverage, interest cover, equity ratio

Scenarios built into the data
  * Dividend bridge: CHF 60m is drawn on 10 April 2025 for the dividend and repaid on 27 June.
  * Acquisition: CHF 260m is drawn on 14 April 2026 to pay for a bolt-on acquisition, rolled
    on 14 July with CHF 100m repaid, and CHF 160m is still drawn at the end of September.
  * Headroom tightens: in Q2 2026 a one-off charge (a customer insolvency) cuts quarterly EBITDA
    to CHF 52m while the drawing lifts net debt, so net leverage comes closest to the 2.50x limit.
  * Guarantees: rental and customs guarantees for new sites fill most of the CHF 90m sublimit. Two
    guarantees expire within 30 days of the last date without a renewal request.

The dataset starts in October 2024. For the trailing-twelve-month figures of the first test
dates, the quarters before Q4 2024 use the Q4 2024 run rate for interest income.
"""

import numpy as np
import pandas as pd


def build(SEED, DAYS, START, END, AS_OF, fx, BENCH, position, treasury_pnl):
    rng = np.random.default_rng(SEED + 3)
    CAL = pd.date_range(START, END, freq="D")
    fxc = {c: s.reindex(CAL).ffill() for c, s in fx.items()}
    saron = BENCH["CHF"].reindex(CAL).ffill()
    estr = BENCH["EUR"].reindex(CAL).ffill()

    COMMITMENT, SUBLIMIT = 400e6, 90e6
    MARGIN, FEE_SHARE = 0.90, 0.35                 # % p.a. over SARON floored at zero, fee as share of margin
    facility = pd.DataFrame([{
        "FacilityKey": "RCF-2023", "FacilityName": "Multicurrency revolving credit facility",
        "Commitment_CHF": COMMITMENT, "GuaranteeSublimit_CHF": SUBLIMIT,
        "SigningDate": pd.Timestamp("2023-07-03"), "MaturityDate": pd.Timestamp("2028-07-03"),
        "Agent": "Core Bank 1", "Margin_pct": MARGIN, "CommitmentFee_pct_of_margin": FEE_SHARE,
        "MaxNetLeverage": 2.50, "MinInterestCover": 4.00, "MinEquityRatio": 0.30}])
    lenders = pd.DataFrame([("RCF-2023", "B01", 0.30), ("RCF-2023", "B02", 0.25),
                            ("RCF-2023", "B03", 0.25), ("RCF-2023", "B04", 0.20)],
                           columns=["FacilityKey", "BankKey", "Share"])
    lenders["Commitment_CHF"] = lenders["Share"] * COMMITMENT

    # ------------------------------------------------------------------ drawings
    loans = [  # id, draw, repay, amount, purpose
        ("DR-001", "2025-04-10", "2025-06-27", 60e6, "Dividend bridge"),
        ("DR-002", "2026-04-14", "2026-07-14", 260e6, "Bolt-on acquisition"),
        ("DR-003", "2026-07-14", "2026-10-14", 160e6, "Bolt-on acquisition (rolled, CHF 100m repaid)"),
    ]
    dr = []
    for i, d0, d1, amt, purpose in loans:
        d0, d1 = pd.Timestamp(d0), pd.Timestamp(d1)
        base = max(float(saron[d0]), 0.0)
        rate = round(base + MARGIN, 4)
        dr.append({"DrawingID": i, "FacilityKey": "RCF-2023", "DrawDate": d0, "MaturityDate": d1,
                   "Amount_CHF": amt, "Purpose": purpose, "BaseRate_pct": round(base, 4),
                   "AllInRate_pct": rate,
                   "Status": "Outstanding" if d1 > AS_OF else "Repaid"})
    drawings = pd.DataFrame(dr)
    drawn_cal = pd.Series(0.0, index=CAL)
    for _, x in drawings.iterrows():
        drawn_cal[(CAL >= x["DrawDate"]) & (CAL < x["MaturityDate"])] += x["Amount_CHF"]

    # ------------------------------------------------------------------ guarantees
    g_types = {"Customs": 0.8e6, "Rental": 0.6e6, "Performance bond": 2.5e6, "Advance payment": 1.8e6}
    beneficiary = {"Customs": "Customs authority", "Rental": "Landlord",
                   "Performance bond": "Customer", "Advance payment": "Customer"}
    tenor = {"Customs": 24, "Rental": 36, "Performance bond": 18, "Advance payment": 12}
    g_ent = {"SIG-CH02": "CHF", "SIG-DE01": "EUR", "SIG-FR01": "EUR", "SIG-IT01": "EUR",
             "SIG-PL01": "PLN", "SIG-US01": "USD", "SIG-SG01": "SGD"}
    issue_days = list(DAYS[rng.integers(0, 40, 14)]) + [DAYS[i] for i in sorted(rng.integers(0, len(DAYS), 46))]
    g = []
    for d in issue_days:
        t = rng.choice(list(g_types), p=[0.30, 0.25, 0.25, 0.20])
        ent = rng.choice(list(g_ent))
        ccy = g_ent[ent]
        amt_chf = float(np.clip(rng.lognormal(np.log(g_types[t]), 0.5), 0.1e6, 6e6))
        if d >= pd.Timestamp("2026-01-01") and t in ("Rental", "Customs"):
            amt_chf *= 1.8                       # new sites and customs warehouses in 2026
        g.append({"FacilityKey": "RCF-2023", "EntityKey": ent,
                  "BankKey": rng.choice(["B01", "B02", "B03", "B04"], p=[0.35, 0.15, 0.25, 0.25]),
                  "GuaranteeType": t, "Beneficiary": beneficiary[t], "Currency": ccy,
                  "Amount_LC": round(amt_chf / float(fxc[ccy][d]), -3), "IssueDate": d,
                  "ExpiryDate": d + pd.DateOffset(months=tenor[t])})
    guar = pd.DataFrame(g).sort_values(["IssueDate", "Amount_LC"]).reset_index(drop=True)
    guar.insert(0, "GuaranteeID", [f"GU-{i + 1:04d}" for i in range(len(guar))])
    # scenario: two guarantees expire within 30 days of the last date and nobody has asked to renew
    live = guar[(guar["IssueDate"] <= AS_OF) & (guar["ExpiryDate"] > AS_OF)].sort_values("ExpiryDate")
    near = list(live.index[:2])
    guar.loc[near[0], "ExpiryDate"] = AS_OF + pd.Timedelta(days=12)
    guar.loc[near[1], "ExpiryDate"] = AS_OF + pd.Timedelta(days=26)
    guar["RenewalRequested"] = np.where(guar.index.isin(near), "No",
                                        np.where(guar["ExpiryDate"] <= AS_OF, "Not needed", "Not yet due"))
    soon = (guar["ExpiryDate"] > AS_OF) & (guar["ExpiryDate"] <= AS_OF + pd.Timedelta(days=90)) & ~guar.index.isin(near)
    guar.loc[soon, "RenewalRequested"] = "Yes"
    guar["Status"] = np.where(guar["ExpiryDate"] <= AS_OF, "Expired", "Outstanding")

    def guarantees_chf(d):
        x = guar[(guar["IssueDate"] <= d) & (guar["ExpiryDate"] > d)]
        return float((x["Amount_LC"] * [round(float(fxc[c][d]), 5) for c in x["Currency"]]).sum())  # published rates

    # ------------------------------------------------------------------ daily utilisation
    util = pd.DataFrame({"Date": DAYS})
    util["Drawn_CHF"] = [drawn_cal[d] for d in DAYS]
    util["Guarantees_CHF"] = [round(guarantees_chf(d), 0) for d in DAYS]
    util["Utilised_CHF"] = util["Drawn_CHF"] + util["Guarantees_CHF"]
    util["Available_CHF"] = COMMITMENT - util["Utilised_CHF"]
    util["Utilisation"] = (util["Utilised_CHF"] / COMMITMENT).round(4)
    util["SublimitUsage"] = (util["Guarantees_CHF"] / SUBLIMIT).round(4)
    util.insert(1, "FacilityKey", "RCF-2023")

    # ------------------------------------------------------------------ quarterly covenant pack
    q_all = pd.date_range("2024-03-31", END, freq="QE")
    ebitda = dict(zip(q_all, [62, 65, 67, 70, 68, 63, 72, 76, 74, 52, 78]))
    ebitda = {k: v * 1e6 for k, v in ebitda.items()}
    BOND, BOND_RATE = 500e6, 1.50
    TERM_EUR, TERM_MARGIN = 200e6, 1.25
    LEASES, LEASE_RATE = 140e6, 3.00
    pnl = treasury_pnl[(treasury_pnl["Scenario"] == "Actual") & (treasury_pnl["Line"] == "Interest income")]
    inc_q = pnl.groupby(pnl["Month"].dt.to_period("Q"))["Amount_CHF"].sum()
    inc_q.index = inc_q.index.to_timestamp(how="end").normalize()

    def quarter_interest(q):
        days = CAL[(CAL > q - pd.offsets.QuarterEnd(1)) & (CAL <= q)]
        if len(days) == 0:                       # quarters before the dataset: Q4 2024 run rate
            days = CAL[(CAL >= pd.Timestamp(START)) & (CAL <= pd.Timestamp("2024-12-31"))]
        bond = BOND * BOND_RATE / 100 * len(days) / 360
        term = float(sum(TERM_EUR * (max(estr[d], 0) + TERM_MARGIN) / 100 / 360 * fxc["EUR"][d] for d in days))
        lease = LEASES * LEASE_RATE / 100 * len(days) / 360
        rcf = 0.0
        for _, x in drawings.iterrows():
            n = ((days >= x["DrawDate"]) & (days < x["MaturityDate"])).sum()
            rcf += x["Amount_CHF"] * x["AllInRate_pct"] / 100 * n / 360
        # commitment fee on the undrawn, unused part, averaged over weekly samples
        undrawn = sum(COMMITMENT - drawn_cal[d] - guarantees_chf(d) for d in days[::7]) / len(days[::7])
        fee = undrawn * MARGIN * FEE_SHARE / 100 * len(days) / 360
        income = float(inc_q.get(q, inc_q.iloc[0]))
        return {"BondInterest_CHF": bond, "TermLoanInterest_CHF": term,
                "LeaseInterest_CHF": lease, "RCFInterest_CHF": rcf, "CommitmentFee_CHF": fee,
                "InterestIncome_CHF": income}

    q_int = {q: quarter_interest(q) for q in q_all}
    tests = pd.date_range("2024-12-31", END, freq="QE")
    net_assets_lc = {"EUR": 420e6, "USD": 310e6, "PLN": 520e6, "SGD": 90e6}
    OTHER_LIAB = 980e6
    equity, prev = 1_040e6, None
    cash_by_day = position.groupby("Date")["Balance_CHF"].sum()
    rows = []
    for q in tests:
        qd = DAYS[DAYS <= q][-1]
        pdy = DAYS[DAYS <= prev][-1] if prev is not None else DAYS[0]
        translation = sum(v * (fx[c][qd] - fx[c][pdy]) for c, v in net_assets_lc.items())
        net_income = 0.55 * ebitda[q] * rng.lognormal(0, 0.03)
        dividend = 110e6 if q.month == 6 else 0.0
        equity = equity + net_income - dividend + translation
        cash = float(cash_by_day[qd])
        rcf_drawn = float(drawn_cal[qd])
        gross = BOND + TERM_EUR * fx["EUR"][qd] + LEASES + rcf_drawn
        ltm_q = [x for x in q_all if q - pd.DateOffset(months=12) < x <= q]
        ltm_ebitda = sum(ebitda[x] for x in ltm_q)
        comp = {k: sum(q_int[x][k] for x in ltm_q) for k in q_int[q]}
        expense = sum(v for k, v in comp.items() if k != "InterestIncome_CHF")
        net_interest = expense - comp["InterestIncome_CHF"]
        total_assets = equity + gross + OTHER_LIAB * rng.lognormal(0, 0.01)
        rows.append({"QuarterEnd": q, "TestDate": qd, "LTM_EBITDA_CHF": round(ltm_ebitda, 0),
                     "Quarter_EBITDA_CHF": ebitda[q], "GrossDebt_CHF": round(gross, 0),
                     "RCFDrawn_CHF": rcf_drawn, "Cash_CHF": round(cash, 0), "NetDebt_CHF": round(gross - cash, 0),
                     **{f"LTM_{k}": round(v, 0) for k, v in comp.items()},
                     "LTM_NetInterest_CHF": round(net_interest, 0),
                     "Equity_CHF": round(equity, 0), "TotalAssets_CHF": round(total_assets, 0),
                     "NetIncome_CHF": round(net_income, 0), "Dividend_CHF": dividend,
                     "Translation_CHF": round(translation, 0)})
        prev = q
    cov = pd.DataFrame(rows)
    cov["NetLeverage"] = (cov["NetDebt_CHF"] / cov["LTM_EBITDA_CHF"]).round(4)
    cov["InterestCover"] = (cov["LTM_EBITDA_CHF"] / cov["LTM_NetInterest_CHF"]).round(4)
    cov["EquityRatio"] = (cov["Equity_CHF"] / cov["TotalAssets_CHF"]).round(4)
    f = facility.iloc[0]
    cov["MaxNetLeverage"], cov["MinInterestCover"], cov["MinEquityRatio"] = (
        f["MaxNetLeverage"], f["MinInterestCover"], f["MinEquityRatio"])
    cov["LeverageHeadroom"] = (1 - cov["NetLeverage"] / cov["MaxNetLeverage"]).round(4)
    cov["EbitdaBuffer"] = (1 - cov["NetDebt_CHF"] / (cov["MaxNetLeverage"] * cov["LTM_EBITDA_CHF"])).round(4)
    ok = (cov["NetLeverage"] <= cov["MaxNetLeverage"]) & (cov["InterestCover"] >= cov["MinInterestCover"]) & \
         (cov["EquityRatio"] >= cov["MinEquityRatio"])
    cov["Compliance"] = np.where(ok, "Compliant", "Breach")

    return {"DimFacility": facility, "DimFacilityLender": lenders, "FactFacilityDrawings": drawings,
            "FactFacilityUtilisation": util, "FactGuarantees": guar, "FactCovenantTest": cov}
