"""
Cross-check of the dashboard numbers with pandas.

Recomputes the headline measures from the CSV files, independently of the
DAX model and of the SQL views, so the figures on the Power BI pages can be
checked against a second and a third calculation.

Run:  python src/reconcile_dashboard.py data
"""

import sys
from pathlib import Path

import pandas as pd

IHB = "SIG-CH01"          # holding company and in-house bank
PL_BANK = "B06"           # Regional Bank PL


def compute(data="data"):
    """Return the headline figures as a flat dict (amounts in CHF, shares as fractions)."""
    data = Path(data)
    liq = pd.read_csv(data / "FactLiquidityPosition.csv", parse_dates=["Date"])
    bank = pd.read_csv(data / "DimBank.csv").set_index("BankKey")
    spreads = pd.read_csv(data / "FactCreditSpreads.csv", parse_dates=["Date"])
    fc = pd.read_csv(data / "FactCashForecast.csv", parse_dates=["WeekStart"])
    fees = pd.read_csv(data / "FactBankFees.csv", parse_dates=["FeeMonth"])
    pnl = pd.read_csv(data / "FactTreasuryPnL.csv", parse_dates=["Month"])

    r = {}
    as_of = liq["Date"].max()
    r["as_of"] = as_of.date().isoformat()

    # Liquidity
    today = liq[liq["Date"] == as_of]
    r["cash_chf"] = today["Balance_CHF"].sum()
    r["outside_ihb_chf"] = today.loc[today["EntityKey"] != IHB, "Balance_CHF"].sum()
    r["outside_ihb_share"] = r["outside_ihb_chf"] / r["cash_chf"]

    # Counterparty limits
    exposure = (liq[liq["CounterpartyType"] == "Bank"]
                .groupby(["Date", "BankKey"])["Balance_CHF"].sum().unstack(fill_value=0))
    util = exposure.div(bank["CounterpartyLimit_CHF"])
    r["max_utilisation_today"] = util.loc[as_of].max()
    pl = util[PL_BANK]
    r["pl_peak_exposure_chf"] = exposure[PL_BANK].max()
    r["pl_peak_utilisation"] = pl.max()
    r["pl_peak_date"] = pl.idxmax().date().isoformat()
    first80, first100 = pl[pl > 0.8].index.min(), pl[pl > 1].index.min()
    r["pl_first_over_80"] = first80.date().isoformat()
    r["pl_first_over_100"] = first100.date().isoformat()
    r["pl_weeks_of_warning"] = (first100 - first80).days / 7
    r["pl_days_over_limit"] = int((pl > 1).sum())
    last = spreads[spreads["Date"] == spreads["Date"].max()].set_index("BankKey")["CreditSpread_bps"]
    r["pl_spread_start_bps"] = spreads.loc[spreads["BankKey"] == PL_BANK, "CreditSpread_bps"].iloc[0]
    r["pl_spread_end_bps"] = last[PL_BANK]

    # Forecast quality
    fc["abs_err"] = (fc["Forecast_CHF"] - fc["Actual_CHF"]).abs()
    base = fc.loc[fc["HorizonWeeks"] == 1, "Actual_CHF"].abs().sum()
    for h in (1, 4, 13):
        r[f"wape_{h}w"] = fc.loc[fc["HorizonWeeks"] == h, "abs_err"].sum() / base
    rec = fc[fc["FlowCategory"] == "Customer receipts"]
    rec_actual = rec.loc[rec["HorizonWeeks"] == 1, "Actual_CHF"].sum()
    r["receipts_bias_13w"] = rec.loc[rec["HorizonWeeks"] == 13, "Forecast_CHF"].sum() / rec_actual - 1
    net = fc[fc["FlowCategory"] != "Intercompany"]
    weeks = sorted(net["WeekStart"].unique())[-13:]
    last13 = net[net["WeekStart"].isin(weeks)]
    r["last13w_actual_chf"] = last13.loc[last13["HorizonWeeks"] == 1, "Actual_CHF"].sum()
    r["last13w_fcst13w_chf"] = last13.loc[last13["HorizonWeeks"] == 13, "Forecast_CHF"].sum()

    # Bank fees: Core Bank 3 payments tariff, Jan-Sep 2026 vs Jan-Sep 2025
    b3 = fees[(fees["BankKey"] == "B03") & (fees["FeeCategory"] == "Payments & collections")]
    ytd = lambda y: b3[(b3["FeeMonth"].dt.year == y) & (b3["FeeMonth"].dt.month <= 9)]["Amount_CHF"].sum()
    r["b03_payments_fees_yoy"] = ytd(2026) / ytd(2025) - 1
    tot = lambda y: fees[(fees["FeeMonth"].dt.year == y) & (fees["FeeMonth"].dt.month <= 9)]["Amount_CHF"].sum()
    r["fees_ytd_2026_chf"] = tot(2026)
    r["fees_yoy_2026"] = tot(2026) / tot(2025) - 1

    # Treasury P&L: budget variance
    last_actual = pnl.loc[pnl["Scenario"] == "Actual", "Month"].max()
    pnl["Year"] = pnl["Month"].dt.year
    for y in (2025, 2026):
        p = pnl[pnl["Year"] == y]
        to_date = p[p["Month"] <= last_actual]
        s = lambda df, sc, line: df.loc[(df["Scenario"] == sc) & (df["Line"] == line), "Amount_CHF"].sum()
        r[f"interest_actual_ytd_{y}_chf"] = s(to_date, "Actual", "Interest income")
        r[f"interest_budget_ytd_{y}_chf"] = s(to_date, "Budget", "Interest income")
        total_act = to_date.loc[to_date["Scenario"] == "Actual", "Amount_CHF"].sum()
        total_bud = to_date.loc[to_date["Scenario"] == "Budget", "Amount_CHF"].sum()
        r[f"pnl_variance_ytd_{y}_chf"] = total_act - total_bud
        outturn = (p.loc[(p["Scenario"] == "Actual") & (p["Month"] <= last_actual), "Amount_CHF"].sum() +
                   p.loc[(p["Scenario"] == "Forecast Q2") & (p["Month"] > last_actual), "Amount_CHF"].sum())
        r[f"pnl_outturn_fy_{y}_chf"] = outturn
        r[f"pnl_budget_fy_{y}_chf"] = p.loc[p["Scenario"] == "Budget", "Amount_CHF"].sum()
    b3p = pnl[(pnl["Year"] == 2026) & (pnl["Month"] <= last_actual) &
              (pnl["Line"] == "Bank fees") & (pnl["BankKey"] == "B03")]
    act = b3p.loc[b3p["Scenario"] == "Actual", "Amount_CHF"].sum()
    bud = b3p.loc[b3p["Scenario"] == "Budget", "Amount_CHF"].sum()
    r["b03_fees_vs_budget_2026"] = act / bud - 1

    # Term deposits: pricing against the best quote and the benchmark, weighted by CHF principal
    dep = pd.read_csv(data / "FactTermDeposits.csv", parse_dates=["StartDate", "MaturityDate"])
    fxr = pd.read_csv(data / "MarketFXRates.csv", parse_dates=["Date"])
    quotes = pd.read_csv(data / "FactDepositQuotes.csv", parse_dates=["QuoteMonth"])
    bench = pd.read_csv(data / "MarketBenchmarkRates.csv", parse_dates=["Date"])
    dep = dep.merge(fxr, left_on=["StartDate", "Currency"], right_on=["Date", "CurrencyCode"]).drop(columns="Date")
    dep["Principal_CHF"] = dep["Principal_LC"] * dep["CHF_per_unit"]
    dep["QuoteMonth"] = dep["StartDate"].dt.to_period("M").dt.to_timestamp()
    best = quotes.groupby(["QuoteMonth", "Currency", "Tenor"], as_index=False)["QuotedRate_pct"].max()
    dep = dep.merge(best, on=["QuoteMonth", "Currency", "Tenor"], how="left")
    dep = dep.merge(bench[["Date", "Currency", "Rate_pct"]], left_on=["StartDate", "Currency"],
                    right_on=["Date", "Currency"], how="left")
    w = dep["Principal_CHF"] / dep["Principal_CHF"].sum()
    r["deposits_vs_best_quote_bps"] = (w * (dep["InterestRate_pct"] - dep["QuotedRate_pct"])).sum() * 100
    r["deposits_vs_benchmark_bps"] = (w * (dep["InterestRate_pct"] - dep["Rate_pct"])).sum() * 100
    r["deposits_outstanding_chf"] = dep.loc[dep["Status"] == "Outstanding", "Principal_CHF"].sum()
    r["deposits_share_below_best"] = (dep["InterestRate_pct"] < dep["QuotedRate_pct"] - 1e-9).mean()

    b01 = fees[(fees["BankKey"] == "B01") & (fees["FeeCategory"] == "Connectivity & eBanking")]
    window = lambda a, b: b01.loc[b01["FeeMonth"].between(a, b), "Amount_CHF"].sum()
    r["b01_connectivity_fees_change"] = window("2025-10-01", "2026-06-01") / window("2024-10-01", "2025-06-01") - 1
    b03 = util["B03"]
    r["b03_breach_day"] = b03[b03 > 1].index.min().date().isoformat()

    # FX execution: spreads weighted by CHF notional, cost = half the spread on the notional
    fx = pd.read_csv(data / "FactFXDeals.csv")
    wavg = lambda g: (g["Notional_CHF"] * g["Spread_bps"]).sum() / g["Notional_CHF"].sum()
    r["fx_deals"] = len(fx)
    r["fx_volume_chf"] = fx["Notional_CHF"].sum()
    r["fx_spread_bps"] = wavg(fx)
    r["fx_cost_chf"] = (fx["Notional_CHF"] * fx["Spread_bps"] / 2 / 10000).sum()
    r["fx_platform_share"] = fx.loc[fx["ExecutionChannel"] == "Multi-bank platform", "Notional_CHF"].sum() / r["fx_volume_chf"]
    r["fx_eurpln_spread_bps"] = wavg(fx[fx["CurrencyPair"] == "EUR/PLN"])
    r["fx_eurusd_spread_bps"] = wavg(fx[fx["CurrencyPair"] == "EUR/USD"])
    r["fx_b06_spread_bps"] = wavg(fx[fx["BankKey"] == "B06"])
    r["fx_b01_spread_bps"] = wavg(fx[fx["BankKey"] == "B01"])
    r.update(hedging(data))
    r.update(facility(data))
    r.update(cash_pool(data))
    r.update(controls(data))
    r.update(stress(data))
    return r


def hedging(data):
    """FX hedging programme figures, recomputed with pandas."""
    data = Path(data)
    rd = lambda name, dates=(): pd.read_csv(data / f"{name}.csv", parse_dates=list(dates))
    cov = rd("FactHedgeCoverage", ["SnapshotDate", "ExposureMonth"])
    hedges = rd("FactFXHedges", ["TradeDate", "MaturityDate", "ExposureMonth"])
    actual = rd("FactFXExposureActual", ["ExposureMonth"])
    budget = rd("DimBudgetRate")
    val = rd("FactHedgeValuation", ["SnapshotDate"])
    fxr = rd("MarketFXRates", ["Date"])
    r = {}

    cov["absExp"], cov["absHed"] = cov["Exposure_CHF"].abs(), cov["Hedged_CHF"].abs()
    by_bucket = cov.groupby(["SnapshotDate", "Currency", "HorizonBucket"])[["absExp", "absHed"]].sum()
    by_bucket["ratio"] = by_bucket["absHed"] / by_bucket["absExp"]
    group = cov.groupby(["SnapshotDate", "HorizonBucket"])[["absExp", "absHed"]].sum()
    last = cov["SnapshotDate"].max()
    for bucket, key in (("1–3 months", "1_3m"), ("4–6 months", "4_6m"), ("7–12 months", "7_12m")):
        g = group.loc[(last, bucket)]
        r[f"hedge_ratio_{key}"] = g["absHed"] / g["absExp"]
    pol = rd("DimHedgePolicy").set_index("HorizonBucket")
    bb = by_bucket.reset_index().join(pol, on="HorizonBucket")
    r["hedge_policy_breaches"] = int(((bb["ratio"] < bb["MinRatio"]) | (bb["ratio"] > bb["MaxRatio"])).sum())
    usd = bb[(bb["Currency"] == "USD") & (bb["HorizonBucket"] == "1–3 months")].set_index("SnapshotDate")["ratio"]
    r["usd_cover_low_1_3m"], r["usd_cover_low_date"] = usd.min(), usd.idxmin().date().isoformat()
    r["eur_cover_peak_1_3m"] = bb[(bb["Currency"] == "EUR") & (bb["HorizonBucket"] == "1–3 months")]["ratio"].max()
    r["hedge_deals"] = len(hedges)
    r["hedge_closeouts"] = int((hedges["DealType"] == "Close-out").sum())

    spot = fxr.set_index(["Date", "CurrencyCode"])["CHF_per_unit"]
    catch = hedges[(hedges["Currency"] == "USD") & (hedges["TradeDate"] == "2026-05-29") &
                   hedges["ExposureMonth"].between("2026-04-01", "2026-09-01")]
    r["usd_catchup_notional"] = catch["Notional_LC"].sum()
    r["usd_catchup_cost_chf"] = (catch["Notional_LC"] *
                                 (spot[(pd.Timestamp("2026-03-31"), "USD")] - catch["SpotAtTrade"])).sum()
    fp = hedges["ForwardPoints_CHF"]
    r["hedge_carry_total_chf"] = fp.sum()
    r["hedge_carry_usd_share"] = fp[hedges["Currency"] == "USD"].sum() / fp.sum()

    hedges["HedgedValue"] = hedges["Notional_LC"] * hedges["ContractRate"]
    hm = hedges.groupby(["Currency", "ExposureMonth"])[["Notional_LC", "HedgedValue", "ForwardPoints_CHF"]].sum()
    a = actual.join(hm, on=["Currency", "ExposureMonth"]).fillna(0)
    a["Year"] = a["ExposureMonth"].dt.year
    a = a.merge(budget, on=["Year", "Currency"])
    a["achieved"] = a["HedgedValue"] + (a["Actual_LC"] - a["Notional_LC"]) * a["AvgSpot"]
    a["budget"] = a["Actual_LC"] * a["BudgetRate"]
    a["unhedged"] = a["Actual_LC"] * a["AvgSpot"]
    y = a.groupby(["Year", "Currency"])[["achieved", "budget", "unhedged", "ForwardPoints_CHF"]].sum()
    r["usd_2025_hedged_vs_budget_chf"] = y.loc[(2025, "USD"), "achieved"] - y.loc[(2025, "USD"), "budget"]
    r["usd_2025_unhedged_vs_budget_chf"] = y.loc[(2025, "USD"), "unhedged"] - y.loc[(2025, "USD"), "budget"]
    r["usd_2026_hedge_result_chf"] = y.loc[(2026, "USD"), "achieved"] - y.loc[(2026, "USD"), "unhedged"]
    r["usd_2026_forward_points_chf"] = y.loc[(2026, "USD"), "ForwardPoints_CHF"]

    now = cov[cov["SnapshotDate"] == last]
    r["sens_unhedged_chf"] = 0.10 * now["Exposure_CHF"].sum()
    r["sens_hedged_chf"] = 0.10 * (now["Exposure_CHF"] - now["Hedged_CHF"]).sum()
    v = val[val["SnapshotDate"] == val["SnapshotDate"].max()]
    r["hedge_mtm_chf"] = v["MTM_CHF"].sum()
    r["hedge_mtm_b02_chf"] = v.loc[v["BankKey"] == "B02", "MTM_CHF"].sum()

    return r



def facility(data):
    """Credit facility, covenant pack and guarantee register figures, recomputed with pandas.

    Ratios are rebuilt from their parts rather than read from the stored ratio columns."""
    data = Path(data)
    rd = lambda name, dates=(): pd.read_csv(data / f"{name}.csv", parse_dates=list(dates))
    fac = rd("DimFacility").iloc[0]
    dr = rd("FactFacilityDrawings", ["DrawDate", "MaturityDate"])
    guar = rd("FactGuarantees", ["IssueDate", "ExpiryDate"])
    cov = rd("FactCovenantTest", ["QuarterEnd", "TestDate"]).sort_values("QuarterEnd").reset_index(drop=True)
    fxr = rd("MarketFXRates", ["Date"])
    days = sorted(rd("FactLiquidityPosition", ["Date"])["Date"].unique())
    spot = fxr.set_index(["Date", "CurrencyCode"])["CHF_per_unit"]
    r = {}

    def drawn(d):
        return dr.loc[(dr["DrawDate"] <= d) & (dr["MaturityDate"] > d), "Amount_CHF"].sum()

    def guarantees(d):
        live = guar[(guar["IssueDate"] <= d) & (guar["ExpiryDate"] > d)]
        return (live["Amount_LC"] * [spot[(d, c)] for c in live["Currency"]]).sum()

    used = pd.Series({d: drawn(d) + round(guarantees(d), 0) for d in days})
    util = used / fac["Commitment_CHF"]
    r["facility_peak_utilisation"] = round(util.max(), 4)
    r["facility_peak_date"] = util.idxmax().date().isoformat()
    r["facility_min_available_chf"] = fac["Commitment_CHF"] - used.max()
    last, first = cov["TestDate"].iloc[-1], cov["TestDate"].iloc[0]
    r["facility_drawn_asof_chf"] = drawn(last)
    r["facility_available_asof_chf"] = fac["Commitment_CHF"] - used[last]
    r["sublimit_usage_asof"] = round(round(guarantees(last), 0) / fac["GuaranteeSublimit_CHF"], 4)
    r["sublimit_usage_first"] = round(round(guarantees(first), 0) / fac["GuaranteeSublimit_CHF"], 4)

    lev = cov["NetDebt_CHF"] / cov["LTM_EBITDA_CHF"]
    parts = ["LTM_BondInterest_CHF", "LTM_TermLoanInterest_CHF", "LTM_LeaseInterest_CHF",
             "LTM_RCFInterest_CHF", "LTM_CommitmentFee_CHF"]
    cover = cov["LTM_EBITDA_CHF"] / (cov[parts].sum(axis=1) - cov["LTM_InterestIncome_CHF"])
    eq = cov["Equity_CHF"] / cov["TotalAssets_CHF"]
    lev4, cover4, eq4 = lev.round(4), cover.round(4), eq.round(4)
    r["leverage_peak"] = lev4.max()
    r["leverage_peak_quarter"] = cov.loc[lev4.idxmax(), "QuarterEnd"].date().isoformat()
    r["leverage_headroom_min"] = (1 - lev4 / fac["MaxNetLeverage"]).min()
    r["leverage_asof"], r["interest_cover_asof"] = lev4.iloc[-1], cover4.iloc[-1]
    r["ebitda_buffer_asof"] = 1 - cov["NetDebt_CHF"].iloc[-1] / (
        fac["MaxNetLeverage"] * cov["LTM_EBITDA_CHF"].iloc[-1])
    r["interest_cover_first"] = cover4.iloc[0]
    r["equity_ratio_min"] = eq4.min()
    r["equity_ratio_min_quarter"] = cov.loc[eq4.idxmin(), "QuarterEnd"].date().isoformat()
    r["covenant_breaches"] = int(((lev4 > fac["MaxNetLeverage"]) | (cover4 < fac["MinInterestCover"]) |
                                  (eq4 < fac["MinEquityRatio"])).sum())
    r["translation_total_chf"] = cov["Translation_CHF"].sum()

    asof = pd.Timestamp(days[-1])
    live = guar[(guar["IssueDate"] <= asof) & (guar["ExpiryDate"] > asof)].copy()
    live["Amount_CHF"] = live["Amount_LC"] * [spot[(asof, c)] for c in live["Currency"]]
    live["Days"] = (live["ExpiryDate"] - asof).dt.days
    r["guarantees_outstanding"] = len(live)
    r["guarantees_outstanding_chf"] = live["Amount_CHF"].sum()
    r["guarantees_due_90d"] = int((live["Days"] <= 90).sum())
    act = live[(live["Days"] <= 90) & (live["RenewalRequested"] == "No")]
    r["guarantees_no_renewal"], r["guarantees_no_renewal_chf"] = len(act), act["Amount_CHF"].sum()
    return r


def cash_pool(data):
    """Cash pool, intercompany and statement monitor figures, recomputed with pandas.

    Intercompany balances are rebuilt from the opening position and the sweeps."""
    data = Path(data)
    rd = lambda name, dates=(): pd.read_csv(data / f"{name}.csv", parse_dates=list(dates))
    pool = rd("DimPoolAccount").set_index("PoolAccountID")
    sw = rd("FactPoolSweeps", ["Date"]).sort_values(["PoolAccountID", "Date"])
    ii = rd("FactICInterest", ["Month"])
    st = rd("FactStatementArrival", ["StatementDate"])
    acc = rd("DimBankAccount")
    rep = rd("FactReportedPosition", ["PositionDate"])
    r = {}
    sw["IC"] = sw.groupby("PoolAccountID")["Sweep_LC"].cumsum() + sw["PoolAccountID"].map(pool["OpeningICBalance_LC"])
    fr = sw[sw["PoolAccountID"] == "PA-EUR-FR"].set_index("Date")["IC"]
    over = fr < -pool.loc["PA-EUR-FR", "ICBorrowingLimit_LC"]
    r["ic_fr_first_over_limit"] = over[over].index.min().date().isoformat()
    r["ic_fr_days_over_limit"] = int(over.sum())
    last = sw[sw["Date"] == sw["Date"].max()].set_index("PoolAccountID")["IC"]
    r["ic_fr_balance_asof"], r["ic_de_balance_asof"] = last["PA-EUR-FR"], last["PA-EUR-DE"]
    eur = [a for a in last.index if pool.loc[a, "Currency"] == "EUR"]
    r["eur_pool_net_asof"] = last[eur].sum()
    y = ii[ii["Month"].dt.year == 2026].groupby("PoolAccountID")["Interest_CHF"].sum()
    r["ic_interest_fr_2026_chf"], r["ic_interest_de_2026_chf"] = y["PA-EUR-FR"], y["PA-EUR-DE"]
    ontime = st["Status"] == "On time"
    r["statements_on_time_share"] = ontime.mean()
    b06 = st["AccountID"].isin(acc.loc[acc["BankKey"] == "B06", "AccountID"])
    r["b06_on_time_share"] = ontime[b06].mean()
    runs = []
    for a, g in st.sort_values("StatementDate").groupby("AccountID"):
        late = (g["Status"] != "On time").values
        dates = g["StatementDate"].values
        i = 0
        while i < len(late):
            if late[i]:
                j = i
                while j + 1 < len(late) and late[j + 1]:
                    j += 1
                if j - i + 1 >= 3:
                    runs.append((pd.Timestamp(dates[i]), j - i + 1))
                i = j + 1
            else:
                i += 1
    r["statement_outages"] = len(runs)
    r["outage_first_statement"] = min(runs)[0].date().isoformat()
    r["outage_statements_late"] = max(n for _, n in runs)
    pl = rep[(rep["BankKey"] == "B06") & rep["PositionDate"].between("2026-09-22", "2026-09-30")]
    g = (pl.groupby("PositionDate")["Reported_CHF"].sum() - pl.groupby("PositionDate")["Actual_CHF"].sum())
    r["pl_outage_gap_max_chf"], r["pl_outage_gap_date"] = g.max(), g.idxmax().date().isoformat()
    r["stale_mornings_share"] = rep.groupby("PositionDate")["Stale"].any().mean()
    return r


def controls(data):
    """Bank access, onboarding and control matrix figures, recomputed with pandas."""
    data = Path(data)
    rd = lambda name, dates=(): pd.read_csv(data / f"{name}.csv", parse_dates=list(dates))
    ppl = rd("DimPerson", ["LeaveDate"])
    sig = rd("FactSignatory", ["ValidTo"])
    eb = rd("FactEBankingUser", ["ActiveFrom", "ActiveTo"])
    onb = rd("FactOnboarding")
    ctl = rd("DimControl").set_index("ControlID")
    tst = rd("FactControlTest", ["QuarterEnd"])
    asof = rd("FactStatementArrival", ["StatementDate"])["StatementDate"].max()
    r = {}
    m = sig.merge(ppl, on="PersonID")
    m = m[m["LeaveDate"].notna() & (m["LeaveDate"] <= asof) & (m["ValidTo"].isna() | (m["ValidTo"] > asof))]
    r["leaver_mandates_open"] = len(m)
    r["leaver_days_since"] = int((asof - m["LeaveDate"]).dt.days.max())
    act = eb[(eb["ActiveFrom"] <= asof) & (eb["ActiveTo"].isna() | (eb["ActiveTo"] > asof))]
    r["sod_conflicts"] = int((act.groupby(["BankKey", "PersonID"])["Rights"].nunique() > 1).sum())
    mx, se = onb[onb["NewEntityKey"] == "SIG-MX01"], onb[onb["NewEntityKey"] == "SIG-SE01"]
    r["onboarding_mx_kyc_days_late"] = mx.loc[mx["Step"] == "KYC approved", "DaysLate"].iloc[0]
    r["onboarding_mx_open_steps"] = int((mx["Status"] == "Open").sum())
    r["onboarding_se_max_days_late"] = se["DaysLate"].max()
    q3 = tst[tst["QuarterEnd"] == "2026-09-30"]
    exc = q3[q3["Exceptions"] > 0]
    r["controls_tested_q3_2026"] = len(q3)
    r["controls_exceptions_q3_2026"] = len(exc)
    r["key_controls_exceptions_q3_2026"] = int((exc["ControlID"].map(ctl["KeyControl"]) == "Yes").sum())
    r["control_tests_with_exceptions"] = int((tst["Exceptions"] > 0).sum())
    r["tc12_breach_days"] = int(tst.loc[tst["ControlID"] == "TC-12", "Exceptions"].sum())
    return r


def stress(data):
    """Liquidity stress test and look-through, recomputed with pandas from the source tables.

    Uses only positions, term deposits, weekly actuals, the facility, the hedge book and the
    fund holdings, plus the scenario parameters. It does not read the stress result tables.
    """
    data = Path(data)
    rd = lambda name, dates=(): pd.read_csv(data / f"{name}.csv", parse_dates=list(dates))
    pos = rd("FactLiquidityPosition", ["Date"])
    td = rd("FactTermDeposits", ["StartDate", "MaturityDate"])
    fxr = rd("MarketFXRates", ["Date"])
    cf = rd("FactCashForecast", ["WeekStart"])
    util = rd("FactFacilityUtilisation", ["Date"])
    lenders = rd("DimFacilityLender")
    sc = rd("DimStressScenario").set_index("ScenarioKey")
    funds = rd("DimFund").set_index("FundKey")
    hv = rd("FactHedgeValuation", ["SnapshotDate"])
    lt = rd("FactMMFLookThrough", ["QuarterEnd"]).merge(rd("DimIssuer"), on="IssuerKey")
    bank = rd("DimBank").set_index("BankKey")
    pol = rd("DimLiquidityPolicy").iloc[0]
    H = int(pol["HorizonWeeks"])

    days = pos["Date"].drop_duplicates().sort_values()
    wk = cf[cf["HorizonWeeks"] == 1].pivot_table(index="WeekStart", columns="FlowCategory",
                                                   values="Actual_CHF", aggfunc="sum", fill_value=0)
    rate_of = lambda c, d: fxr[(fxr["CurrencyCode"] == c) & (fxr["Date"] <= d)]["CHF_per_unit"].iloc[-1]
    rows, cp = [], []
    for q in pd.date_range("2024-12-31", days.max(), freq="QE"):
        d = days[days <= q].iloc[-1]
        p = pos[pos["Date"] == d].copy()
        hist = wk[(wk.index <= d) & (wk.index > d - pd.Timedelta(weeks=H))].mean()
        rec = hist["Customer receipts"]
        op = hist["Supplier payments"] + hist["Payroll"] + hist["Taxes"]
        reserve = -op * 52 / 12 * pol["MinReserveMonths"]
        nxt = wk[(wk.index > d) & (wk.index <= d + pd.Timedelta(weeks=H))]["Dividends"]
        div = pd.Series(0.0, index=range(1, H + 1))
        for ws, v in nxt.items():
            div[min(H, max(1, (ws - d).days // 7 + 1))] += v
        direct = p[p["CounterpartyType"] == "Bank"].groupby("BankKey")["Balance_CHF"].sum()
        failed = direct.idxmax()

        # every source with the week it can be used
        p["Week"] = p["Instrument"].map({"Current account": 0, "Notice account": 5, "Money market fund": 0})
        vnav = p["FundKey"].map(funds["FundType"]).eq("Standard VNAV")
        p.loc[vnav, "Week"] = 1
        p = p[p["Instrument"] != "Term deposit"]
        src = p[["BankKey", "FundKey", "Currency", "Week", "Balance_CHF"]].assign(Kind=p["Instrument"], VNAV=vnav)
        live = td[(td["StartDate"] <= d) & (td["MaturityDate"] > d)].copy()
        live["Balance_CHF"] = [x * rate_of(c, d) for x, c in zip(live["Principal_LC"], live["Currency"])]
        live["Week"] = -(-(live["MaturityDate"] - d).dt.days // 7)
        live = live[live["Week"] <= H].assign(FundKey=None, Kind="Term deposit", VNAV=False)
        avail = util.loc[util["Date"] == d, "Available_CHF"].iloc[0]
        fac = lenders.assign(Balance_CHF=avail * lenders["Share"], Currency="CHF", Week=0, FundKey=None,
                             Kind="Facility", VNAV=False)
        src = pd.concat([src, live[src.columns], fac[src.columns]], ignore_index=True)

        for k, s in sc.iterrows():
            v = src["Balance_CHF"].copy()
            if s["BankFailure"] == "Yes":
                v[(src["BankKey"] == failed) & src["FundKey"].isna()] = 0
            v[src["Currency"] != "CHF"] /= 1 + s["CHFAppreciation"]
            if s["VNAVGated"] == "Yes":
                v[src["VNAV"]] = 0
            v[(src["Kind"] == "Money market fund") & ~src["VNAV"]] *= 1 - s["LVNAVFee"]
            v = v.round(0)
            liq = v[src["Week"] == 0].sum()
            path = [liq]
            for w in range(1, H + 1):
                liq += round(v[src["Week"] == w].sum(), 0) + round(rec * s["ReceiptsFactor"], 0) \
                       + round(op + hist["Capex"] + div[w], 0)
                path.append(liq)
            path = pd.Series(path)
            below = path[path < round(reserve, 0)]
            rows.append({"q": q, "s": k, "low": path.min(), "head": path.min() - round(reserve, 0),
                         "opening": path[0], "first_below": below.index.min() if len(below) else None})

        # full counterparty exposure: accounts and deposits + positive MTM + fund look-through
        mtm = hv[hv["SnapshotDate"] == q].groupby("BankKey")["MTM_CHF"].apply(lambda x: x.clip(lower=0).sum())
        look = lt[(lt["QuarterEnd"] == q) & lt["LinkedBankKey"].notna()].groupby("LinkedBankKey")["Exposure_CHF"].sum()
        for b, row in bank.iterrows():
            dm = direct.get(b, 0) + mtm.get(b, 0)
            cp.append({"q": q, "b": b, "direct": direct.get(b, 0), "without": dm, "lt": look.get(b, 0),
                       "total": dm + look.get(b, 0), "limit": row["CounterpartyLimit_CHF"], "top": b == failed})
    t, c = pd.DataFrame(rows), pd.DataFrame(cp)
    g = lambda q, s, col: t[(t["q"] == q) & (t["s"] == s)][col].iloc[0]
    r = {"stress_tests": len(t), "stress_reserve_used": int((t["head"] < 0).sum()),
         "stress_exhausted": int((t["low"] < 0).sum()), "stress_lowest_chf": t["low"].min(),
         "stress_lowest_quarter": t.loc[t["low"].idxmin(), "q"].date().isoformat(),
         "stress_jun26_base_headroom_chf": g("2026-06-30", "S0", "head"),
         "stress_sep26_base_headroom_chf": g("2026-09-30", "S0", "head"),
         "stress_sep26_combined_headroom_chf": g("2026-09-30", "S4", "head"),
         "stress_mar26_bankfail_first_week": g("2026-03-31", "S2", "first_below"),
         "stress_jun26_opening_chf": g("2026-06-30", "S0", "opening"),
         "stress_customer_first_breach": t[(t["s"] == "S1") & (t["head"] < 0)]["q"].min().date().isoformat(),
         "stress_b01_largest_quarters": int(c[c["top"] & (c["b"] == "B01")].shape[0])}
    br = c[(c["without"] <= c["limit"]) & (c["total"] > c["limit"])]
    r.update(lookthrough_breaches=len(br), lookthrough_breach_quarter=br["q"].iloc[0].date().isoformat(),
             lookthrough_breach_bank=br["b"].iloc[0],
             lookthrough_breach_direct_util=round(br["direct"].iloc[0] / br["limit"].iloc[0], 4),
             lookthrough_breach_total_util=round(br["total"].iloc[0] / br["limit"].iloc[0], 4),
             lookthrough_breach_chf=br["lt"].iloc[0])
    corp = lt[lt["IssuerType"] == "Corporate"].groupby(["QuarterEnd", "IssuerKey"])["Exposure_CHF"].sum()
    r["max_nonbank_issuer_chf"] = corp.max()
    return r

def main():
    r = compute(sys.argv[1] if len(sys.argv) > 1 else "data")
    m = lambda v: f"CHF {v / 1e6:7.2f}m"
    print(f"As of {r['as_of']}\n")
    print(f"Cash                          {m(r['cash_chf'])}")
    print(f"Outside the in-house bank     {m(r['outside_ihb_chf'])}  ({r['outside_ihb_share']:.1%})")
    print(f"Max bank utilisation today    {r['max_utilisation_today']:.1%}")
    print("\nRegional Bank PL")
    print(f"  first above 80%   {r['pl_first_over_80']}")
    print(f"  first above 100%  {r['pl_first_over_100']}  ({r['pl_weeks_of_warning']:.1f} weeks later)")
    print(f"  peak              {m(r['pl_peak_exposure_chf'])} = {r['pl_peak_utilisation']:.1%} on {r['pl_peak_date']}")
    print(f"  business days over limit {r['pl_days_over_limit']}")
    print(f"  credit spread {r['pl_spread_start_bps']:.1f} -> {r['pl_spread_end_bps']:.1f} bps")
    print("\nForecast WAPE   " + "  ".join(f"{h}w {r[f'wape_{h}w']:.1%}" for h in (1, 4, 13)))
    print(f"Receipts bias at 13 weeks {r['receipts_bias_13w']:+.1%}")
    print(f"Last 13 weeks: actual {m(r['last13w_actual_chf'])}, 13-week forecast {m(r['last13w_fcst13w_chf'])}")
    print(f"\nBank fees Jan-Sep 2026        {m(r['fees_ytd_2026_chf'])}  ({r['fees_yoy_2026']:+.1%} YoY)")
    print(f"Core Bank 3 payment fees YoY  {r['b03_payments_fees_yoy']:+.1%}")
    print(f"Core Bank 3 fees vs budget    {r['b03_fees_vs_budget_2026']:+.1%}")
    print(f"\nTerm deposits: {r['deposits_vs_best_quote_bps']:+.1f} bps vs best quote, "
          f"{r['deposits_vs_benchmark_bps']:+.1f} bps vs benchmark, outstanding {m(r['deposits_outstanding_chf'])}")
    for y in (2025, 2026):
        print(f"\nTreasury P&L {y}")
        print(f"  interest income YTD  actual {m(r[f'interest_actual_ytd_{y}_chf'])}  "
              f"budget {m(r[f'interest_budget_ytd_{y}_chf'])}")
        print(f"  total variance YTD   {m(r[f'pnl_variance_ytd_{y}_chf'])}")
        print(f"  full year            outturn {m(r[f'pnl_outturn_fy_{y}_chf'])}  "
              f"budget {m(r[f'pnl_budget_fy_{y}_chf'])}")


if __name__ == "__main__":
    main()
