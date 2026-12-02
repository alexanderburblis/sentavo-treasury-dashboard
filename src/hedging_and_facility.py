"""
FX hedging programme, revolving credit facility, guarantees and covenants
=========================================================================

Called from generate_data.py after every other table is built. It uses its own
random stream (SEED + 2), so every table generated before it stays identical.

Tables
  DimHedgePolicy        hedge ratio corridor by horizon bucket
  FactFXExposure        forecast net FX exposure: month-end snapshot x currency x exposure month
  FactFXExposureActual  realised net exposure and average spot by month
  DimBudgetRate         budget FX rate per currency and year
  FactFXHedges          hedge book: FX forwards and close-outs, deal level
  FactHedgeCoverage     hedged against forecast exposure: snapshot x currency x exposure month
  FactHedgeValuation    mark-to-market of live hedges at each month-end, by deal
  DimFacility           the revolving credit facility and its guarantee sublimit
  FactGuarantees        bank guarantees, deal level
  FactCovenantTest      quarterly covenant tests: leverage and equity ratio

Sign convention for FX: exposure is positive when the group is long the foreign
currency (net receipts) and negative when it is short (net payments). A hedge
notional is positive when the group sells the foreign currency forward.
Rates are CHF per unit of foreign currency.

Scenarios built into the data
  * USD forecast upgrade: at the March 2026 month-end the USD forecast for
    April to September 2026 rises by 45%, and USD hedges are not topped up at the
    March and April month-ends. Near-term USD cover falls below the policy minimum.
  * EUR forecast cut: at the November 2025 month-end the EUR forecast for
    December 2025 to May 2026 falls by 35%. Hedges already placed exceed the
    forecast and are closed out only at the January 2026 month-end.
  * Carry: selling USD forward against CHF costs the rate differential (SOFR
    against SARON), which is far larger than the execution spread.
  * Guarantee sublimit: new site, customs and rental guarantees fill the
    ancillary sublimit of the revolving facility.
  * Equity ratio: the April dividend and CHF strength (translation of foreign
    net assets) narrow the equity-ratio headroom each second quarter.
"""

import numpy as np
import pandas as pd


def build(SEED, DAYS, START, END, AS_OF, fx, BENCH, position, dim_bank):
    rng = np.random.default_rng(SEED + 2)
    CAL = pd.date_range(START, "2027-12-31", freq="D")
    fxc = {c: s.reindex(CAL).ffill() for c, s in fx.items()}
    last_fx_day = DAYS[-1]

    # Illustrative short rates for the hedge currencies (NOT market data)
    def step(steps):
        s = pd.Series(np.nan, index=CAL)
        for d, v in steps:
            s[s.index >= pd.Timestamp(d)] = v
        return s.ffill()

    rates = {c: s.reindex(CAL).ffill() for c, s in BENCH.items()}
    rates["GBP"] = step([(START, 4.95), ("2024-11-07", 4.70), ("2025-02-06", 4.45),
                         ("2025-05-08", 4.20), ("2025-08-07", 3.95), ("2025-11-06", 3.70)])
    rates["PLN"] = step([(START, 5.80), ("2025-05-08", 5.30), ("2025-09-04", 4.80),
                         ("2025-12-04", 4.30), ("2026-03-05", 4.05)])
    rates["SGD"] = step([(START, 3.30), ("2025-01-15", 2.60), ("2025-06-02", 1.90), ("2026-01-15", 1.60)])

    def spot(ccy, d):
        d = min(pd.Timestamp(d), last_fx_day)
        return float(fxc[ccy][d])

    def fwd(ccy, d, mat):
        """Covered interest parity, ACT/360, CHF per unit."""
        d = pd.Timestamp(d)
        t = max((pd.Timestamp(mat) - d).days, 0) / 360
        r_chf = rates["CHF"][d] / 100
        r_ccy = rates[ccy][d] / 100
        return spot(ccy, d) * (1 + r_chf * t) / (1 + r_ccy * t)

    # ------------------------------------------------------------------
    # Hedge policy corridor
    # ------------------------------------------------------------------
    policy = pd.DataFrame([
        ("1–3 months", 1, 1, 3, 0.70, 0.80, 1.00),
        ("4–6 months", 2, 4, 6, 0.50, 0.60, 0.80),
        ("7–12 months", 3, 7, 12, 0.25, 0.40, 0.60),
    ], columns=["HorizonBucket", "BucketSort", "FromMonth", "ToMonth", "MinRatio", "TargetRatio", "MaxRatio"])

    def bucket(h):
        return policy.loc[(policy["FromMonth"] <= h) & (policy["ToMonth"] >= h)].iloc[0]

    # ------------------------------------------------------------------
    # Underlying monthly net exposure (LC), true and realised
    # ------------------------------------------------------------------
    CCYS = {"EUR": 38e6, "USD": 32e6, "GBP": 6e6, "PLN": -18e6, "SGD": 9e6}
    exp_months = pd.date_range("2024-11-01", "2027-09-01", freq="MS")
    true = {}
    for c, base in CCYS.items():
        trend = np.linspace(1.0, 1.18 if c in ("USD", "SGD") else 1.08, len(exp_months))
        season = 1 + 0.10 * np.sin(2 * np.pi * (exp_months.month.values - 3) / 12)
        true[c] = pd.Series(base * trend * season * rng.lognormal(0, 0.06, len(exp_months)), index=exp_months)

    snapshots = [DAYS[DAYS <= m - pd.Timedelta(days=1)][-1]
                 for m in pd.date_range("2024-11-01", "2026-10-01", freq="MS")]

    USD_EVENT = pd.Timestamp("2026-03-31")
    EUR_EVENT = pd.Timestamp("2025-11-28")

    def scenario_factor(c, snap, m):
        f = 1.0
        if c == "USD" and pd.Timestamp("2026-04-01") <= m <= pd.Timestamp("2026-09-01") and snap >= USD_EVENT:
            f *= 1.45
        if c == "EUR" and pd.Timestamp("2025-12-01") <= m <= pd.Timestamp("2026-05-01") and snap >= EUR_EVENT:
            f *= 0.65
        return f

    exp_rows = []
    for snap in snapshots:
        s_month = pd.Timestamp(snap.year, snap.month, 1)
        for c in CCYS:
            for h in range(1, 13):
                m = s_month + pd.DateOffset(months=h)
                if m not in true[c].index:
                    continue
                sd = 0.03 + 0.012 * h
                val = true[c][m] * scenario_factor(c, snap, m) * (1 + rng.normal(0, sd))
                b = bucket(h)
                exp_rows.append((snap, c, m, h, b["HorizonBucket"], round(val, -3),
                                 round(val * spot(c, snap), 0)))
    exposure = pd.DataFrame(exp_rows, columns=["SnapshotDate", "Currency", "ExposureMonth", "HorizonMonths",
                                               "HorizonBucket", "Exposure_LC", "Exposure_CHF"])

    # realised exposure for months that have closed (Nov 2024 - Sep 2026)
    act_rows = []
    for m in pd.date_range("2024-11-01", "2026-09-01", freq="MS"):
        days = DAYS[(DAYS >= m) & (DAYS < m + pd.DateOffset(months=1))]
        for c in CCYS:
            val = true[c][m] * scenario_factor(c, pd.Timestamp("2099-01-01"), m) * (1 + rng.normal(0, 0.025))
            avg = float(np.mean([fx[c][d] for d in days]))
            act_rows.append((m, c, round(val, -3), round(avg, 5)))
    exposure_actual = pd.DataFrame(act_rows, columns=["ExposureMonth", "Currency", "Actual_LC", "AvgSpot"])

    # budget rates: average spot of the September before each year (October 2024 for 2025)
    br = []
    for yr, (a, b) in {2025: ("2024-10-01", "2024-10-31"), 2026: ("2025-09-01", "2025-09-30")}.items():
        d = DAYS[(DAYS >= a) & (DAYS <= b)]
        for c in CCYS:
            br.append((yr, c, round(float(np.mean([fx[c][x] for x in d])), 4)))
    budget_rates = pd.DataFrame(br, columns=["Year", "Currency", "BudgetRate"])

    # ------------------------------------------------------------------
    # Hedge programme: layered top-up at each month-end
    # ------------------------------------------------------------------
    BANKS = {"EUR": {"B01": .30, "B03": .25, "B04": .30, "B05": .15},
             "USD": {"B02": .45, "B01": .35, "B04": .20},
             "GBP": {"B01": .60, "B04": .40},
             "PLN": {"B03": .60, "B06": .40},
             "SGD": {"B02": .50, "B07": .50}}
    hedges, k = [], 1
    for snap in snapshots:
        cur = exposure[exposure["SnapshotDate"] == snap]
        for _, r in cur.iterrows():
            c, m, e = r["Currency"], r["ExposureMonth"], r["Exposure_LC"]
            b = bucket(r["HorizonMonths"])
            existing = sum(x["Notional_LC"] for x in hedges
                           if x["Currency"] == c and x["ExposureMonth"] == m)
            ratio = existing / e if e else 0
            target = b["TargetRatio"] * e
            mat = m + pd.Timedelta(days=14)
            deal_type, amount = None, 0.0
            if ratio < b["TargetRatio"] - 0.05:
                if c == "USD" and snap in (pd.Timestamp("2026-03-31"), pd.Timestamp("2026-04-30")):
                    continue  # scenario: no USD top-up for two month-ends
                deal_type, amount = "Forward", target - existing
            elif ratio > b["MaxRatio"]:
                if c == "EUR" and EUR_EVENT <= snap < pd.Timestamp("2026-01-30"):
                    continue  # scenario: over-hedge closed out only at the January month-end
                deal_type, amount = "Close-out", target - existing
            if deal_type is None:
                continue
            amount = round(amount / 1e5) * 1e5
            if amount == 0:
                continue
            banks = BANKS[c]
            bank = rng.choice(list(banks), p=np.array(list(banks.values())) / sum(banks.values()))
            s0 = spot(c, snap)
            f0 = fwd(c, snap, mat)
            spread = (0.0002 if c in ("EUR", "USD", "GBP") else 0.0008) * s0
            # we sell foreign forward when amount > 0: the bank pays slightly less
            contract = f0 - np.sign(amount) * spread / 2
            hedges.append({"HedgeID": f"HF-{k:05d}", "TradeDate": snap, "MaturityDate": mat, "ExposureMonth": m,
                           "Currency": c, "CurrencyPair": f"{c}/CHF", "DealType": deal_type, "BankKey": bank,
                           "EntityKey": "SIG-CH01", "Direction": "Sell" if amount > 0 else "Buy",
                           "Notional_LC": amount, "SpotAtTrade": round(s0, 6), "ContractRate": round(contract, 6),
                           "HedgeDesignation": "Cash flow hedge"})
            k += 1
    hedges = pd.DataFrame(hedges)
    hedges["ForwardPoints_CHF"] = ((hedges["ContractRate"] - hedges["SpotAtTrade"]) * hedges["Notional_LC"]).round(2)
    hedges["Notional_CHF"] = (hedges["Notional_LC"].abs() * hedges["SpotAtTrade"]).round(0)
    matured = hedges["MaturityDate"] <= AS_OF
    hedges["SpotAtMaturity"] = [round(spot(c, d), 6) if mt else np.nan
                                for c, d, mt in zip(hedges["Currency"], hedges["MaturityDate"], matured)]
    hedges["Realised_CHF"] = ((hedges["ContractRate"] - hedges["SpotAtMaturity"]) * hedges["Notional_LC"]).round(2)
    hedges["Status"] = np.where(matured, "Matured", "Live")

    # coverage: hedges traded on or before each snapshot, by exposure month
    cov = exposure.copy()
    hedged = []
    for snap, c, m in zip(cov["SnapshotDate"], cov["Currency"], cov["ExposureMonth"]):
        sel = hedges[(hedges["Currency"] == c) & (hedges["ExposureMonth"] == m) & (hedges["TradeDate"] <= snap)]
        hedged.append(sel["Notional_LC"].sum())
    cov["Hedged_LC"] = hedged
    cov["Hedged_CHF"] = [round(h * spot(c, s), 0) for h, c, s in zip(cov["Hedged_LC"], cov["Currency"], cov["SnapshotDate"])]
    cov = cov.merge(policy[["HorizonBucket", "MinRatio", "TargetRatio", "MaxRatio"]], on="HorizonBucket")
    cov["HedgeRatio"] = (cov["Hedged_LC"] / cov["Exposure_LC"]).round(4)
    cov["PolicyStatus"] = np.select([cov["HedgeRatio"] < cov["MinRatio"], cov["HedgeRatio"] > cov["MaxRatio"]],
                                    ["Under-hedged", "Over-hedged"], "Within policy")
    coverage = cov.sort_values(["SnapshotDate", "Currency", "ExposureMonth"]).reset_index(drop=True)

    # valuation of live hedges at each month-end
    val_rows = []
    for snap in snapshots:
        live = hedges[(hedges["TradeDate"] <= snap) & (hedges["MaturityDate"] > snap)]
        for _, x in live.iterrows():
            mtm = (x["ContractRate"] - fwd(x["Currency"], snap, x["MaturityDate"])) * x["Notional_LC"]
            val_rows.append((snap, x["HedgeID"], x["BankKey"], x["Currency"], round(mtm, 2)))
    valuation = pd.DataFrame(val_rows, columns=["SnapshotDate", "HedgeID", "BankKey", "Currency", "MTM_CHF"])

    # ------------------------------------------------------------------
    # Revolving credit facility, guarantees and covenants
    # ------------------------------------------------------------------
    facility = pd.DataFrame([("RCF-2023", "Multicurrency revolving credit facility", 300e6, 75e6,
                              pd.Timestamp("2023-07-03"), pd.Timestamp("2028-07-03"), "Core Bank 1",
                              3.0, 0.33)],
                            columns=["FacilityKey", "FacilityName", "Commitment_CHF", "GuaranteeSublimit_CHF",
                                     "SigningDate", "MaturityDate", "Agent", "MaxLeverage", "MinEquityRatio"])
    g_types = {"Customs": (0.8e6, 0.25), "Rental": (0.6e6, 0.25), "Performance bond": (2.5e6, 0.30),
               "Advance payment": (1.8e6, 0.20)}
    g_ent = {"SIG-CH02": "CHF", "SIG-DE01": "EUR", "SIG-FR01": "EUR", "SIG-IT01": "EUR",
             "SIG-PL01": "PLN", "SIG-US01": "USD", "SIG-SG01": "SGD"}
    g_rows, gk = [], 1
    # stock at the start, then issuance that grows with new sites
    issue_days = list(DAYS[rng.integers(0, 40, 14)]) + [DAYS[i] for i in sorted(rng.integers(0, len(DAYS), 46))]
    for d in issue_days:
        t = rng.choice(list(g_types), p=[0.30, 0.25, 0.25, 0.20])
        mu, _ = g_types[t]
        ent = rng.choice(list(g_ent))
        ccy = g_ent[ent]
        amt_chf = float(np.clip(rng.lognormal(np.log(mu), 0.5), 0.1e6, 6e6))
        if d >= pd.Timestamp("2026-01-01") and t in ("Rental", "Customs"):
            amt_chf *= 1.8  # new sites and customs warehouses in 2026
        amt_lc = round(amt_chf / spot(ccy, d), -3)
        tenor = {"Customs": 24, "Rental": 36, "Performance bond": 18, "Advance payment": 12}[t]
        expiry = d + pd.DateOffset(months=int(tenor))
        bank = rng.choice(["B01", "B02", "B03", "B04"], p=[0.35, 0.15, 0.25, 0.25])
        g_rows.append((f"GU-{gk:04d}", "RCF-2023", ent, bank, t, ccy, amt_lc, d, expiry))
        gk += 1
    guarantees = pd.DataFrame(g_rows, columns=["GuaranteeID", "FacilityKey", "EntityKey", "BankKey", "GuaranteeType",
                                               "Currency", "Amount_LC", "IssueDate", "ExpiryDate"])
    guarantees = guarantees.sort_values("IssueDate").reset_index(drop=True)
    guarantees["GuaranteeID"] = [f"GU-{i + 1:04d}" for i in range(len(guarantees))]
    guarantees["Status"] = np.where(guarantees["ExpiryDate"] <= AS_OF, "Expired", "Outstanding")

    quarters = pd.date_range("2024-12-31", END, freq="QE")
    ebitda_q = {}
    q_all = pd.date_range("2024-03-31", END, freq="QE")
    base = [62, 65, 67, 70, 68, 63, 72, 76, 74, 69, 79, 82]
    for q, v in zip(q_all, base):
        ebitda_q[q] = v * 1e6
    debt = {"Bond 2029 (CHF)": 500e6, "Term loan (EUR)": 200e6, "Lease liabilities": 140e6}
    net_assets_lc = {"EUR": 420e6, "USD": 310e6, "PLN": 520e6, "SGD": 90e6}
    other_liab = 980e6
    equity = 1_040e6
    prev_q = pd.Timestamp("2024-09-30")
    cash_by_day = position.groupby("Date")["Balance_CHF"].sum()
    cov_rows = []
    for q in quarters:
        qd = DAYS[DAYS <= q][-1]
        pd_ = DAYS[DAYS <= prev_q][-1] if (DAYS <= prev_q).any() else DAYS[0]
        translation = sum(v * (fx[c][qd] - fx[c][pd_]) for c, v in net_assets_lc.items())
        net_income = 0.55 * ebitda_q[q] * rng.lognormal(0, 0.03)
        dividend = 110e6 if q.month == 6 else 0.0
        equity = equity + net_income - dividend + translation
        cash = float(cash_by_day[qd])
        gross = debt["Bond 2029 (CHF)"] + debt["Term loan (EUR)"] * fx["EUR"][qd] + debt["Lease liabilities"]
        ltm = sum(ebitda_q[x] for x in q_all if q - pd.DateOffset(months=12) < x <= q)
        total_assets = equity + gross + other_liab * rng.lognormal(0, 0.01)
        cov_rows.append({"QuarterEnd": q, "TestDate": qd, "LTM_EBITDA_CHF": round(ltm, 0),
                         "GrossDebt_CHF": round(gross, 0), "Cash_CHF": round(cash, 0),
                         "NetDebt_CHF": round(gross - cash, 0), "Equity_CHF": round(equity, 0),
                         "TotalAssets_CHF": round(total_assets, 0), "NetIncome_CHF": round(net_income, 0),
                         "Dividend_CHF": dividend, "Translation_CHF": round(translation, 0)})
        prev_q = q
    covenants = pd.DataFrame(cov_rows)
    covenants["Leverage"] = (covenants["NetDebt_CHF"] / covenants["LTM_EBITDA_CHF"]).round(4)
    covenants["EquityRatio"] = (covenants["Equity_CHF"] / covenants["TotalAssets_CHF"]).round(4)
    covenants["MaxLeverage"] = 3.0
    covenants["MinEquityRatio"] = 0.33

    return {
        "DimHedgePolicy": policy,
        "FactFXExposure": exposure,
        "FactFXExposureActual": exposure_actual,
        "DimBudgetRate": budget_rates,
        "FactFXHedges": hedges,
        "FactHedgeCoverage": coverage,
        "FactHedgeValuation": valuation,
        "DimFacility": facility,
        "FactGuarantees": guarantees,
        "FactCovenantTest": covenants,
    }
