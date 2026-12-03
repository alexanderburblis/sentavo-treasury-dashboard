"""
Quarterly liquidity stress test and money market fund look-through
==================================================================

Called from generate_data.py last, on its own random stream (SEED + 6), so no
earlier table changes. Everything is built from the tables already generated:
the liquidity position, term deposits, the 13-week cash flows, the credit
facility and the FX hedge valuations.

What it answers each quarter
  * How much liquidity is there, and how fast can it be used? Every source is
    ranked by the week it becomes available: current accounts, AAA money market
    funds and the undrawn committed facility at once, the VNAV fund after two
    days, notice accounts after a month, term deposits at maturity.
  * Does it cover a bad quarter? Five scenarios run the next 13 weeks forward
    from the quarter-end and test the low point against a minimum cash reserve
    of three months of operating outflows.
  * Where is the money really? A look-through of the money market funds adds
    each fund's holdings of bank paper to the direct exposure on that bank, so
    the counterparty limit is tested on the full exposure, not only on deposits.

Tables
  DimLiquidityPolicy         reserve rule, horizon and look-through limits
  DimStressQuarter           the eight quarter-end test dates, shared by the stress and look-through tables
  DimStressScenario          the five scenarios and their parameters
  FactStressBuffer           quarter x scenario x source: amount before and after stress, week available
  FactStressPath             quarter x scenario x week: flows, releases and liquidity
  FactStressTest             quarter x scenario: low point, reserve, headroom, result
  DimIssuer                  issuers held inside the money market funds
  FactMMFLookThrough         quarter x fund x issuer: share of the fund and exposure in CHF
  FactCounterpartyExposure   quarter x bank: direct, FX hedge MTM, look-through, limit

Assumptions
  * Weekly operating flows run at the trailing 13-week actual average by category.
    Dividends are known in advance, so the dividend paid in the next 13 weeks is
    taken as scheduled. Intercompany flows net to zero at group level.
  * Facility drawings that mature inside the horizon are rolled (the facility is committed).
  * Term deposits maturing after week 13 are not counted: breaking them is not assumed.
  * The failed bank in the bank-failure scenarios is the bank with the largest direct
    exposure at the quarter-end. Its accounts and deposits are frozen and its share of the
    undrawn facility is lost. Money market funds it sponsors are segregated and stay available.
"""

import numpy as np
import pandas as pd

HORIZON = 13
RESERVE_MONTHS = 3
COMMITMENT = 400e6

SCENARIOS = pd.DataFrame([
    # key, name, receipts factor, bank failure, CHF move vs other ccy, VNAV gated, LVNAV fee, description
    ("S0", "Base",            1.00, "No",  0.00, "No",  0.000,
     "Next 13 weeks at the trailing run rate, scheduled dividend included."),
    ("S1", "Customer shock",  0.70, "No",  0.00, "No",  0.000,
     "Customer receipts fall 30% for 13 weeks: a large customer fails and others pay later."),
    ("S2", "Bank failure",    1.00, "Yes", 0.00, "No",  0.000,
     "The bank with the largest direct exposure fails: its accounts and deposits are frozen and "
     "its share of the undrawn facility is lost."),
    ("S3", "Market stress",   1.00, "No",  0.10, "Yes", 0.010,
     "The CHF strengthens 10% against every other currency, the VNAV fund suspends redemptions "
     "and the low-volatility funds charge a 1% liquidity fee."),
    ("S4", "Combined",        0.80, "Yes", 0.10, "Yes", 0.010,
     "Receipts fall 20%, the largest bank fails and markets are stressed at the same time."),
], columns=["ScenarioKey", "ScenarioName", "ReceiptsFactor", "BankFailure", "CHFAppreciation",
            "VNAVGated", "LVNAVFee", "Description"])
SCENARIOS["ScenarioSort"] = range(len(SCENARIOS))

ISSUERS = pd.DataFrame([
    # key, name, type, linked counterparty bank
    ("I-B01", "Core Bank 1",                  "Bank (counterparty)", "B01"),
    ("I-B02", "Core Bank 2",                  "Bank (counterparty)", "B02"),
    ("I-B03", "Core Bank 3",                  "Bank (counterparty)", "B03"),
    ("I-B04", "Core Bank 4",                  "Bank (counterparty)", "B04"),
    ("I-B05", "Regional Bank CH",             "Bank (counterparty)", "B05"),
    ("I-OB1", "Other Bank A",                 "Bank (other)",        None),
    ("I-OB2", "Other Bank B",                 "Bank (other)",        None),
    ("I-OB3", "Other Bank C",                 "Bank (other)",        None),
    ("I-CP1", "Corporate CP Issuer 1",        "Corporate",           None),
    ("I-CP2", "Corporate CP Issuer 2",        "Corporate",           None),
    ("I-GOV", "Government and supranational", "Sovereign",           None),
    ("I-REP", "Reverse repo and overnight",   "Repo / overnight",    None),
], columns=["IssuerKey", "IssuerName", "IssuerType", "LinkedBankKey"])

# Base portfolio weights per fund (the remainder after these goes to government paper and repo)
FUND_WEIGHTS = {
    #        B01   B02   B03   B04   B05   OB1   OB2   OB3   CP1   CP2
    "F01": [0.04, 0.00, 0.02, 0.03, 0.00, 0.05, 0.04, 0.03, 0.00, 0.00],   # USD treasury CNAV: mostly government
    "F02": [0.07, 0.05, 0.10, 0.00, 0.03, 0.09, 0.08, 0.07, 0.04, 0.03],   # EUR LVNAV, sponsored by Core Bank 4
    "F03": [0.00, 0.06, 0.10, 0.06, 0.04, 0.08, 0.08, 0.06, 0.05, 0.04],   # EUR LVNAV, sponsored by Core Bank 1
    "F04": [0.06, 0.07, 0.13, 0.07, 0.05, 0.10, 0.09, 0.08, 0.07, 0.06],   # EUR short-term VNAV
}
POLICY = pd.DataFrame([{
    "PolicyKey": "LIQ-2026",
    "HorizonWeeks": HORIZON,
    "MinReserveRule": "Three months of operating outflows (suppliers, payroll, taxes) at the trailing run rate",
    "MinReserveMonths": RESERVE_MONTHS,
    "BankExposureBasis": "Accounts + deposits + positive FX hedge MTM + money market fund look-through",
    "NonBankIssuerLimit_CHF": 10e6,
    "LookThroughFrequency": "Quarterly",
}])


def build(SEED, DAYS, AS_OF, tables):
    rng = np.random.default_rng(SEED + 6)
    pos = tables["FactLiquidityPosition"]
    td = tables["FactTermDeposits"]
    cf = tables["FactCashForecast"]
    util = tables["FactFacilityUtilisation"]
    lenders = tables["DimFacilityLender"]
    hv = tables["FactHedgeValuation"]
    banks = tables["DimBank"]
    funds = tables["DimFund"]
    fxr = tables["MarketFXRates"]

    fx = {c: g.set_index("Date")["CHF_per_unit"] for c, g in fxr.groupby("CurrencyCode")}
    q_ends = pd.date_range("2024-12-31", AS_OF, freq="QE")
    tests = [(q, DAYS[DAYS <= q][-1]) for q in q_ends]

    # weekly actuals by category, horizon-1 rows only so each week is counted once
    wk = cf[cf["HorizonWeeks"] == 1].copy()
    wk["WeekStart"] = pd.to_datetime(wk["WeekStart"])
    wk = wk.groupby(["WeekStart", "FlowCategory"])["Actual_CHF"].sum().unstack(fill_value=0.0)

    fund_type = funds.set_index("FundKey")["FundType"]
    buffers, paths, results, look, cpty = [], [], [], [], []

    for q, d in tests:
        p = pos[pos["Date"] == d]
        # ---------------------------------------------------------- run rate and scheduled items
        hist = wk[(wk.index <= d) & (wk.index > d - pd.Timedelta(weeks=HORIZON))]
        rate = hist.mean()
        receipts = float(rate.get("Customer receipts", 0.0))
        op_out = float(rate.get("Supplier payments", 0) + rate.get("Payroll", 0) + rate.get("Taxes", 0))
        capex = float(rate.get("Capex", 0))
        nxt = wk[(wk.index > d) & (wk.index <= d + pd.Timedelta(weeks=HORIZON))]
        div = np.zeros(HORIZON)
        if "Dividends" in nxt:
            for ws, v in nxt["Dividends"].items():
                w = min(HORIZON, max(1, int((ws - d).days // 7) + 1))
                div[w - 1] += float(v)
        reserve = -op_out * 52 / 12 * RESERVE_MONTHS

        # ---------------------------------------------------------- sources of liquidity
        bank_direct = p[p["CounterpartyType"] == "Bank"].groupby("BankKey")["Balance_CHF"].sum()
        failed = bank_direct.idxmax()
        src = []
        for _, r in p.iterrows():
            inst = r["Instrument"]
            if inst == "Current account":
                week, label = 0, "Current accounts"
            elif inst == "Notice account":
                week, label = 5, "Notice accounts (31 days)"
            elif inst == "Money market fund":
                vn = fund_type[r["FundKey"]] == "Standard VNAV"
                week, label = (1, "VNAV money market fund (T+2)") if vn else (0, "AAA money market funds (same day)")
            else:
                continue                         # term deposits come from the deal table below
            src.append({"Source": label, "BankKey": r["BankKey"], "FundKey": r["FundKey"],
                        "Currency": r["Currency"], "AvailableWeek": week, "Amount_CHF": r["Balance_CHF"]})
        live = td[(pd.to_datetime(td["StartDate"]) <= d) & (pd.to_datetime(td["MaturityDate"]) > d)]
        for _, r in live.iterrows():
            days_left = (pd.Timestamp(r["MaturityDate"]) - d).days
            week = int(np.ceil(days_left / 7))
            amt = r["Principal_LC"] * float(fx[r["Currency"]].asof(d))
            src.append({"Source": "Term deposits" if week <= HORIZON else "Term deposits after week 13",
                        "BankKey": r["BankKey"], "FundKey": None, "Currency": r["Currency"],
                        "AvailableWeek": week if week <= HORIZON else None, "Amount_CHF": amt})
        avail = float(util.loc[util["Date"] == d, "Available_CHF"].iloc[0])
        for _, l in lenders.iterrows():
            src.append({"Source": "Undrawn committed facility", "BankKey": l["BankKey"], "FundKey": None,
                        "Currency": "CHF", "AvailableWeek": 0, "Amount_CHF": avail * l["Share"]})
        src = pd.DataFrame(src)

        for _, s in SCENARIOS.iterrows():
            x = src.copy()
            x["Stressed_CHF"] = x["Amount_CHF"]
            note = pd.Series("", index=x.index)
            if s["BankFailure"] == "Yes":
                hit = (x["BankKey"] == failed) & x["FundKey"].isna()
                x.loc[hit, "Stressed_CHF"] = 0.0
                note[hit] = "Frozen: failed bank"
            if s["CHFAppreciation"]:
                fx_hit = (x["Currency"] != "CHF") & (x["Stressed_CHF"] > 0)
                x.loc[fx_hit, "Stressed_CHF"] /= (1 + s["CHFAppreciation"])
                note[fx_hit & (note == "")] = "Worth less in CHF"
            if s["VNAVGated"] == "Yes":
                g = x["Source"].str.startswith("VNAV")
                x.loc[g, "Stressed_CHF"] = 0.0
                note[g] = "Redemptions suspended"
            if s["LVNAVFee"]:
                f = x["Source"].str.startswith("AAA money market")
                x.loc[f, "Stressed_CHF"] *= (1 - s["LVNAVFee"])
                note[f & (note == "")] = "Liquidity fee"
            x["Note"] = note
            x["Stressed_CHF"] = x["Stressed_CHF"].round(0)
            x["Amount_CHF"] = x["Amount_CHF"].round(0)

            agg = (x.assign(AvailableWeek=x["AvailableWeek"].fillna(-1))
                     .groupby(["Source", "AvailableWeek"], as_index=False)[["Amount_CHF", "Stressed_CHF"]].sum())
            agg["AvailableWeek"] = agg["AvailableWeek"].replace(-1, np.nan)
            for _, a in agg.iterrows():
                buffers.append({"QuarterEnd": q, "TestDate": d, "ScenarioKey": s["ScenarioKey"],
                                "Source": a["Source"], "AvailableWeek": a["AvailableWeek"],
                                "Amount_CHF": a["Amount_CHF"], "Stressed_CHF": a["Stressed_CHF"]})

            counted = x[x["AvailableWeek"].notna()]
            opening = float(counted.loc[counted["AvailableWeek"] == 0, "Stressed_CHF"].sum())
            rel = counted[counted["AvailableWeek"] > 0].groupby("AvailableWeek")["Stressed_CHF"].sum()
            inflow = round(receipts * s["ReceiptsFactor"], 0)
            liq, low, low_week = opening, opening, 0
            below_week = 0 if opening < reserve else None
            for w in range(1, HORIZON + 1):
                release = round(float(rel.get(w, 0.0)), 0)
                outflow = round(op_out + capex + div[w - 1], 0)
                liq = liq + release + inflow + outflow
                if liq < low:
                    low, low_week = liq, w
                if below_week is None and liq < reserve:
                    below_week = w
                paths.append({"QuarterEnd": q, "ScenarioKey": s["ScenarioKey"], "Week": w,
                              "WeekEnding": d + pd.Timedelta(weeks=w), "Inflows_CHF": round(inflow, 0),
                              "Outflows_CHF": round(outflow, 0), "Releases_CHF": round(release, 0),
                              "Liquidity_CHF": round(liq, 0), "Reserve_CHF": round(reserve, 0)})
            headroom = low - reserve
            result = "Above reserve" if headroom >= 0 else ("Reserve used" if low >= 0 else "Liquidity exhausted")
            results.append({"QuarterEnd": q, "TestDate": d, "ScenarioKey": s["ScenarioKey"],
                            "FailedBankKey": failed if s["BankFailure"] == "Yes" else None,
                            "OpeningLiquidity_CHF": round(opening, 0),
                            "LockedBeyondHorizon_CHF": round(float(x.loc[x["AvailableWeek"].isna(), "Amount_CHF"].sum()), 0),
                            "WeeklyReceipts_CHF": round(inflow, 0), "WeeklyOperatingOut_CHF": round(op_out, 0),
                            "WeeklyCapex_CHF": round(capex, 0), "ScheduledDividend_CHF": round(float(div.sum()), 0),
                            "LowPoint_CHF": round(low, 0), "LowPointWeek": low_week,
                            "EndLiquidity_CHF": round(liq, 0), "MinReserve_CHF": round(reserve, 0),
                            "Headroom_CHF": round(headroom, 0),
                            "CoverRatio": round(low / reserve, 4),
                            "FirstWeekBelowReserve": below_week, "Result": result})

        # ---------------------------------------------------------- money market fund look-through
        fbal = p[p["CounterpartyType"] == "Fund"].groupby("FundKey")["Balance_CHF"].sum()
        for fk, bal in fbal.items():
            w = np.array(FUND_WEIGHTS[fk]) * rng.lognormal(0, 0.06, 10)
            gov = 1 - w.sum()
            weights = list(w) + [gov * 0.7, gov * 0.3]
            for ik, share in zip(ISSUERS["IssuerKey"], weights):
                if share <= 0:
                    continue
                look.append({"QuarterEnd": q, "TestDate": d, "FundKey": fk, "IssuerKey": ik,
                             "Share": round(share, 4), "Exposure_CHF": round(bal * round(share, 4), 0)})

        # ---------------------------------------------------------- counterparty exposure on the full basis
        lt = pd.DataFrame([r for r in look if r["QuarterEnd"] == q]).merge(ISSUERS, on="IssuerKey")
        lt_bank = lt.dropna(subset=["LinkedBankKey"]).groupby("LinkedBankKey")["Exposure_CHF"].sum()
        snap = hv[pd.to_datetime(hv["SnapshotDate"]) == q]
        mtm = snap.groupby("BankKey")["MTM_CHF"].apply(lambda v: v.clip(lower=0).sum())
        for _, b in banks.iterrows():
            k = b["BankKey"]
            direct = float(bank_direct.get(k, 0.0))
            m = float(mtm.get(k, 0.0))
            l = float(lt_bank.get(k, 0.0))
            total = direct + m + l
            lim = float(b["CounterpartyLimit_CHF"])
            cpty.append({"QuarterEnd": q, "TestDate": d, "BankKey": k, "Direct_CHF": round(direct, 0),
                         "PositiveMTM_CHF": round(m, 0), "LookThrough_CHF": round(l, 0),
                         "Total_CHF": round(total, 0), "Limit_CHF": lim,
                         "DirectUtilisation": round(direct / lim, 4), "TotalUtilisation": round(total / lim, 4),
                         "Status": ("Over limit only after look-through" if direct + m <= lim < total
                                    else "Over limit" if total > lim else "Within limit")})

    test = pd.DataFrame(results)
    quarters = pd.DataFrame([{"QuarterEnd": q, "TestDate": d, "QuarterLabel": f"Q{q.quarter} {q.year}",
                              "QuarterSort": i} for i, (q, d) in enumerate(tests)])
    return {"DimLiquidityPolicy": POLICY, "DimStressQuarter": quarters, "DimStressScenario": SCENARIOS,
            "FactStressBuffer": pd.DataFrame(buffers), "FactStressPath": pd.DataFrame(paths),
            "FactStressTest": test, "DimIssuer": ISSUERS,
            "FactMMFLookThrough": pd.DataFrame(look), "FactCounterpartyExposure": pd.DataFrame(cpty)}
