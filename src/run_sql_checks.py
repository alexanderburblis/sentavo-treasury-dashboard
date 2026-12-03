"""
SQL checks with DuckDB.

Loads every CSV in data/ as a view, creates the analytical views in sql/,
and compares the SQL results with the figures quoted in the README and with
the pandas reconciliation. Together with DAX in Power BI that gives three
independent calculations of the same numbers.

Run:  python src/run_sql_checks.py            (prints the checks, exits 1 on a mismatch)
      python src/run_sql_checks.py --show     (also prints the breach episodes and data-quality checks)
"""

import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from expected_figures import EXPECTED, matches  # noqa: E402


def connect(data=ROOT / "data", sql=ROOT / "sql"):
    """In-memory DuckDB with one view per CSV and the views in sql/*.sql."""
    con = duckdb.connect()
    for csv in sorted(Path(data).glob("*.csv")):
        con.execute(f"CREATE VIEW {csv.stem} AS SELECT * FROM read_csv_auto('{csv.as_posix()}')")
    for script in sorted(Path(sql).glob("*.sql")):
        con.execute(script.read_text(encoding="utf-8"))
    return con


def compute(con):
    """The headline figures, from SQL only. Same keys as reconcile_dashboard.compute."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    as_of, cash, outside, share = one(
        "SELECT Date, Cash_CHF, Outside_IHB_CHF, Outside_IHB_Share FROM v_cash_daily ORDER BY Date DESC LIMIT 1")
    r.update(as_of=as_of.isoformat(), cash_chf=cash, outside_ihb_chf=outside, outside_ihb_share=share)
    r["max_utilisation_today"] = one(
        "SELECT MAX(Utilisation) FROM v_bank_exposure_daily WHERE Date = (SELECT MAX(Date) FROM v_bank_exposure_daily)")[0]

    days, peak_chf, peak_util, peak_date = one("""
        SELECT SUM(BusinessDaysOver), MAX(PeakExposure_CHF), MAX(PeakUtilisation), ARG_MAX(PeakDate, PeakUtilisation)
        FROM v_limit_breach_episodes WHERE BankKey = 'B06'""")
    r.update(pl_days_over_limit=int(days), pl_peak_exposure_chf=peak_chf,
             pl_peak_utilisation=peak_util, pl_peak_date=peak_date.isoformat())
    first80, first100, weeks = one("""
        SELECT FirstDayOverAlert, FirstDayOver, WeeksOfWarning
        FROM v_breach_early_warning WHERE BankKey = 'B06' AND EpisodeNo = 1""")
    r.update(pl_first_over_80=first80.isoformat(), pl_first_over_100=first100.isoformat(),
             pl_weeks_of_warning=weeks)
    r["pl_spread_start_bps"], r["pl_spread_end_bps"] = one("""
        SELECT ARG_MIN(CreditSpread_bps, Date), ARG_MAX(CreditSpread_bps, Date)
        FROM FactCreditSpreads WHERE BankKey = 'B06'""")

    for h, w in con.execute("SELECT HorizonWeeks, WAPE FROM v_forecast_wape").fetchall():
        r[f"wape_{h}w"] = w
    r["receipts_bias_13w"] = one("SELECT Bias FROM v_receipts_bias WHERE HorizonWeeks = 13")[0]
    r["last13w_actual_chf"], r["last13w_fcst13w_chf"] = one(
        "SELECT CumActual_CHF, CumFcst13W_CHF FROM v_last13w_cumulative ORDER BY WeekStart DESC LIMIT 1")

    r["b03_payments_fees_yoy"] = one("""
        SELECT SUM(Amount_CHF) / SUM(Amount_PY_CHF) - 1 FROM v_bank_fees_yoy
        WHERE BankKey = 'B03' AND FeeCategory = 'Payments & collections'
          AND YEAR(FeeMonth) = 2026 AND MONTH(FeeMonth) <= 9""")[0]
    r["fees_ytd_2026_chf"], r["fees_yoy_2026"] = one("""
        SELECT SUM(Amount_CHF), SUM(Amount_CHF) / SUM(Amount_PY_CHF) - 1 FROM v_bank_fees_yoy
        WHERE YEAR(FeeMonth) = 2026 AND MONTH(FeeMonth) <= 9""")

    for y in (2025, 2026):
        r[f"interest_actual_ytd_{y}_chf"], r[f"interest_budget_ytd_{y}_chf"] = one(
            f"SELECT Actual_CHF, Budget_CHF FROM v_budget_variance_ytd WHERE Year = {y} AND Line = 'Interest income'")
        r[f"pnl_variance_ytd_{y}_chf"] = one(
            f"SELECT SUM(Variance_CHF) FROM v_budget_variance_ytd WHERE Year = {y}")[0]
        r[f"pnl_outturn_fy_{y}_chf"], r[f"pnl_budget_fy_{y}_chf"] = one(
            f"SELECT SUM(Outturn_FY_CHF), SUM(Budget_FY_CHF) FROM v_full_year_outturn WHERE Year = {y}")
    r["b03_fees_vs_budget_2026"] = one("""
        SELECT SUM(Amount_CHF) FILTER (WHERE Scenario = 'Actual')
             / SUM(Amount_CHF) FILTER (WHERE Scenario = 'Budget') - 1
        FROM FactTreasuryPnL, v_pnl_close
        WHERE Line = 'Bank fees' AND BankKey = 'B03' AND YEAR(Month) = 2026 AND Month <= LastActualMonth""")[0]
    r["deposits_vs_best_quote_bps"], r["deposits_vs_benchmark_bps"] = one("""
        SELECT SUM(Principal_CHF * VsBestQuote_bps) / SUM(Principal_CHF),
               SUM(Principal_CHF * VsBenchmark_bps) / SUM(Principal_CHF)
        FROM v_deposit_pricing""")
    r["deposits_outstanding_chf"] = one("SELECT SUM(Principal_CHF) FROM v_maturity_ladder")[0]
    r["deposits_share_below_best"] = one(
        "SELECT AVG(CASE WHEN VsBestQuote_bps < -1e-6 THEN 1.0 ELSE 0.0 END) FROM v_deposit_pricing")[0]
    # Core Bank 1 connectivity fees, Oct 2025 to Jun 2026 against the same months a year earlier
    r["b01_connectivity_fees_change"] = one("""
        SELECT SUM(Amount_CHF) / SUM(Amount_PY_CHF) - 1 FROM v_bank_fees_yoy
        WHERE BankKey = 'B01' AND FeeCategory = 'Connectivity & eBanking'
          AND FeeMonth BETWEEN DATE '2025-10-01' AND DATE '2026-06-01'""")[0]
    r["b03_breach_day"] = one(
        "SELECT FirstDayOver FROM v_limit_breach_episodes WHERE BankKey = 'B03'")[0].isoformat()
    r["fx_deals"], r["fx_volume_chf"], r["fx_spread_bps"], r["fx_cost_chf"], r["fx_platform_share"] = one("""
        SELECT COUNT(*), SUM(Notional_CHF), SUM(Notional_CHF * Spread_bps) / SUM(Notional_CHF),
               SUM(SpreadCost_CHF),
               SUM(Notional_CHF) FILTER (WHERE ExecutionChannel = 'Multi-bank platform') / SUM(Notional_CHF)
        FROM v_fx_deals""")
    r["fx_eurpln_spread_bps"] = one("SELECT Spread_bps FROM v_fx_by_pair WHERE CurrencyPair = 'EUR/PLN'")[0]
    r["fx_eurusd_spread_bps"] = one("SELECT Spread_bps FROM v_fx_by_pair WHERE CurrencyPair = 'EUR/USD'")[0]
    r["fx_b06_spread_bps"] = one("SELECT Spread_bps FROM v_fx_by_bank WHERE BankKey = 'B06'")[0]
    r["fx_b01_spread_bps"] = one("SELECT Spread_bps FROM v_fx_by_bank WHERE BankKey = 'B01'")[0]
    r.update(hedging(con))
    r.update(facility(con))
    r.update(cash_pool(con))
    r.update(controls(con))
    r.update(stress(con))
    return r


def hedging(con):
    """FX hedging programme figures, from SQL only."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    for bucket, key in (("1–3 months", "1_3m"), ("4–6 months", "4_6m"), ("7–12 months", "7_12m")):
        r[f"hedge_ratio_{key}"] = one(f"""
            SELECT HedgeRatio FROM v_hedge_cover_group
            WHERE SnapshotDate = (SELECT MAX(SnapshotDate) FROM v_hedge_cover_group) AND HorizonBucket = '{bucket}'""")[0]
    r["hedge_deals"], r["hedge_closeouts"] = one(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE DealType = 'Close-out') FROM FactFXHedges")
    r["hedge_policy_breaches"] = one("SELECT COUNT(*) FROM v_hedge_policy_breaches")[0]
    low, low_date = one("""
        SELECT MIN(HedgeRatio), ARG_MIN(SnapshotDate, HedgeRatio) FROM v_hedge_cover_bucket
        WHERE Currency = 'USD' AND HorizonBucket = '1–3 months'""")
    r["usd_cover_low_1_3m"], r["usd_cover_low_date"] = low, low_date.isoformat()
    r["eur_cover_peak_1_3m"] = one("""
        SELECT MAX(HedgeRatio) FROM v_hedge_cover_bucket WHERE Currency = 'EUR' AND HorizonBucket = '1–3 months'""")[0]
    # catch-up hedges on 29 May 2026 for the exposure months that should have been topped up on 31 March
    r["usd_catchup_notional"], r["usd_catchup_cost_chf"] = one("""
        SELECT SUM(h.Notional_LC), SUM(h.Notional_LC * (s.CHF_per_unit - h.SpotAtTrade))
        FROM FactFXHedges h JOIN MarketFXRates s ON s.Date = DATE '2026-03-31' AND s.CurrencyCode = h.Currency
        WHERE h.Currency = 'USD' AND h.TradeDate = DATE '2026-05-29'
          AND h.ExposureMonth BETWEEN DATE '2026-04-01' AND DATE '2026-09-01'""")
    r["hedge_carry_total_chf"], r["hedge_carry_usd_share"] = one("""
        SELECT SUM(ForwardPoints_CHF), SUM(ForwardPoints_CHF) FILTER (WHERE Currency = 'USD') / SUM(ForwardPoints_CHF)
        FROM v_hedge_carry""")
    r["usd_2025_hedged_vs_budget_chf"], r["usd_2025_unhedged_vs_budget_chf"] = one("""
        SELECT HedgedVsBudget_CHF, UnhedgedVsBudget_CHF FROM v_hedge_budget_rate_year WHERE Year = 2025 AND Currency = 'USD'""")
    r["usd_2026_hedge_result_chf"], r["usd_2026_forward_points_chf"] = one("""
        SELECT HedgeResult_CHF, ForwardPoints_CHF FROM v_hedge_budget_rate_year WHERE Year = 2026 AND Currency = 'USD'""")
    r["sens_unhedged_chf"], r["sens_hedged_chf"] = one("""
        SELECT SUM(Impact10pctUnhedged_CHF), SUM(Impact10pctHedged_CHF) FROM v_hedge_sensitivity
        WHERE SnapshotDate = (SELECT MAX(SnapshotDate) FROM v_hedge_sensitivity)""")
    r["hedge_mtm_chf"], r["hedge_mtm_b02_chf"] = one("""
        SELECT SUM(MTM_CHF), SUM(MTM_CHF) FILTER (WHERE BankKey = 'B02') FROM v_hedge_mtm_bank
        WHERE SnapshotDate = (SELECT MAX(SnapshotDate) FROM v_hedge_mtm_bank)""")
    return r



def facility(con):
    """Credit facility, covenant pack and guarantee register figures, from SQL only."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    r["facility_peak_utilisation"], peak = one(
        "SELECT MAX(Utilisation), ARG_MAX(Date, Utilisation) FROM FactFacilityUtilisation")
    r["facility_peak_date"] = peak.isoformat()
    r["facility_min_available_chf"] = one("SELECT MIN(Available_CHF) FROM FactFacilityUtilisation")[0]
    r["facility_drawn_asof_chf"], r["facility_available_asof_chf"], r["sublimit_usage_asof"] = one(
        "SELECT Drawn_CHF, Available_CHF, SublimitUsage FROM v_facility_quarter ORDER BY QuarterEnd DESC LIMIT 1")
    r["sublimit_usage_first"] = one("SELECT SublimitUsage FROM v_facility_quarter ORDER BY QuarterEnd LIMIT 1")[0]
    lev, q, head = one("SELECT MAX(NetLeverage), ARG_MAX(QuarterEnd, NetLeverage), MIN(LeverageHeadroom) FROM v_covenant_pack")
    r["leverage_peak"], r["leverage_peak_quarter"], r["leverage_headroom_min"] = lev, q.isoformat(), head
    r["leverage_asof"], r["interest_cover_asof"], r["ebitda_buffer_asof"] = one(
        "SELECT NetLeverage, InterestCover, EbitdaBuffer FROM v_covenant_pack ORDER BY QuarterEnd DESC LIMIT 1")
    r["interest_cover_first"] = one("SELECT InterestCover FROM v_covenant_pack ORDER BY QuarterEnd LIMIT 1")[0]
    r["equity_ratio_min"], q = one("SELECT MIN(EquityRatio), ARG_MIN(QuarterEnd, EquityRatio) FROM v_covenant_pack")
    r["equity_ratio_min_quarter"] = q.isoformat()
    r["covenant_breaches"] = one("SELECT COUNT(*) FROM v_covenant_pack WHERE Compliance <> 'Compliant'")[0]
    r["translation_total_chf"] = one("SELECT SUM(Translation_CHF) FROM v_covenant_pack")[0]
    r["guarantees_outstanding"], r["guarantees_outstanding_chf"] = one(
        "SELECT COUNT(*), SUM(Amount_CHF) FROM v_guarantee_register")
    r["guarantees_due_90d"] = one("SELECT COUNT(*) FROM v_guarantee_register WHERE DaysToExpiry <= 90")[0]
    r["guarantees_no_renewal"], r["guarantees_no_renewal_chf"] = one(
        "SELECT COUNT(*), SUM(Amount_CHF) FROM v_guarantee_actions")
    return r


def cash_pool(con):
    """Cash pool, intercompany and statement monitor figures, from SQL only."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    first, days = one("""SELECT MIN(FirstDay), SUM(BusinessDays) FROM v_ic_limit_breaches WHERE PoolAccountID = 'PA-EUR-FR'""")
    r["ic_fr_first_over_limit"], r["ic_fr_days_over_limit"] = first.isoformat(), int(days)
    r["ic_fr_balance_asof"] = one("SELECT ICBalance_LC FROM v_ic_position WHERE PoolAccountID = 'PA-EUR-FR'")[0]
    r["ic_de_balance_asof"] = one("SELECT ICBalance_LC FROM v_ic_position WHERE PoolAccountID = 'PA-EUR-DE'")[0]
    r["eur_pool_net_asof"] = one("""SELECT NetFromParticipants_LC FROM v_pool_header_daily
        WHERE Currency = 'EUR' AND Date = (SELECT MAX(Date) FROM v_pool_header_daily)""")[0]
    r["ic_interest_fr_2026_chf"] = one("SELECT Interest_CHF FROM v_ic_interest_year WHERE Year = 2026 AND PoolAccountID = 'PA-EUR-FR'")[0]
    r["ic_interest_de_2026_chf"] = one("SELECT Interest_CHF FROM v_ic_interest_year WHERE Year = 2026 AND PoolAccountID = 'PA-EUR-DE'")[0]
    r["statements_on_time_share"] = one(
        "SELECT AVG(CASE WHEN Status = 'On time' THEN 1.0 ELSE 0.0 END) FROM FactStatementArrival")[0]
    r["b06_on_time_share"] = one("SELECT OnTimeShare FROM v_statement_kpis WHERE BankKey = 'B06'")[0]
    n, first, length = one("SELECT COUNT(*), MIN(FirstStatement), MAX(StatementsLate) FROM v_statement_outages")
    r["statement_outages"], r["outage_first_statement"], r["outage_statements_late"] = n, first.isoformat(), length
    gap, d = one("""SELECT MAX(Gap_CHF), ARG_MAX(PositionDate, Gap_CHF) FROM v_position_gap_bank
        WHERE BankKey = 'B06' AND PositionDate BETWEEN DATE '2026-09-22' AND DATE '2026-09-30'""")
    r["pl_outage_gap_max_chf"], r["pl_outage_gap_date"] = gap, d.isoformat()
    r["stale_mornings_share"] = one(
        "SELECT AVG(CASE WHEN StaleAccounts > 0 THEN 1.0 ELSE 0.0 END) FROM v_position_gap_daily")[0]
    return r


def controls(con):
    """Bank access, onboarding and control matrix figures, from SQL only."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    r["leaver_mandates_open"], r["leaver_days_since"] = one("SELECT COUNT(*), MAX(DaysSinceLeaving) FROM v_leaver_mandates")
    r["sod_conflicts"] = one("SELECT COUNT(*) FROM v_ebanking_sod")[0]
    r["onboarding_mx_kyc_days_late"] = one(
        "SELECT DaysLate FROM FactOnboarding WHERE NewEntityKey = 'SIG-MX01' AND Step = 'KYC approved'")[0]
    r["onboarding_mx_open_steps"] = one("SELECT Steps - StepsDone FROM v_onboarding_status WHERE NewEntityKey = 'SIG-MX01'")[0]
    r["onboarding_se_max_days_late"] = one("SELECT MaxDaysLate FROM v_onboarding_status WHERE NewEntityKey = 'SIG-SE01'")[0]
    r["controls_tested_q3_2026"], r["controls_exceptions_q3_2026"], r["key_controls_exceptions_q3_2026"] = one(
        "SELECT Tested, WithExceptions, KeyWithExceptions FROM v_control_summary WHERE QuarterEnd = DATE '2026-09-30'")
    r["control_tests_with_exceptions"] = one("SELECT SUM(WithExceptions) FROM v_control_summary")[0]
    r["tc12_breach_days"] = one("SELECT SUM(Exceptions) FROM FactControlTest WHERE ControlID = 'TC-12'")[0]
    return r


def stress(con):
    """Liquidity stress test and money market fund look-through figures, from SQL only."""
    one = lambda q: con.execute(q).fetchone()
    r = {}
    r["stress_tests"], r["stress_reserve_used"], r["stress_exhausted"] = one("""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE l.LowPoint_CHF < t.MinReserve_CHF), COUNT(*) FILTER (WHERE l.LowPoint_CHF < 0)
        FROM v_stress_low_rebuilt l JOIN FactStressTest t USING (QuarterEnd, ScenarioKey)""")
    r["stress_lowest_chf"], q = one("SELECT MIN(LowPoint_CHF), ARG_MIN(QuarterEnd, LowPoint_CHF) FROM v_stress_low_rebuilt")
    r["stress_lowest_quarter"] = q.isoformat()
    def head(qe, sc):
        return one(f"""SELECT l.LowPoint_CHF - t.MinReserve_CHF FROM v_stress_low_rebuilt l
            JOIN FactStressTest t USING (QuarterEnd, ScenarioKey)
            WHERE QuarterEnd = DATE '{qe}' AND ScenarioKey = '{sc}'""")[0]
    r["stress_jun26_base_headroom_chf"] = head("2026-06-30", "S0")
    r["stress_sep26_base_headroom_chf"] = head("2026-09-30", "S0")
    r["stress_sep26_combined_headroom_chf"] = head("2026-09-30", "S4")
    r["stress_mar26_bankfail_first_week"] = one("""SELECT FirstWeekBelowReserve FROM v_stress_low_rebuilt
        WHERE QuarterEnd = DATE '2026-03-31' AND ScenarioKey = 'S2'""")[0]
    r["stress_jun26_opening_chf"] = one("""SELECT Opening_CHF FROM v_stress_opening_rebuilt
        WHERE QuarterEnd = DATE '2026-06-30' AND ScenarioKey = 'S0'""")[0]
    r["stress_customer_first_breach"] = one("""SELECT MIN(QuarterEnd) FROM v_stress_low_rebuilt l
        JOIN FactStressTest t USING (QuarterEnd, ScenarioKey) WHERE ScenarioKey = 'S1' AND l.LowPoint_CHF < t.MinReserve_CHF""")[0].isoformat()
    r["stress_b01_largest_quarters"] = one("""
        SELECT COUNT(*) FROM (SELECT QuarterEnd, ARG_MAX(BankKey, DirectRebuilt_CHF) AS Top
                              FROM v_counterparty_rebuilt GROUP BY QuarterEnd) WHERE Top = 'B01'""")[0]
    n, qe, bank, d_util, t_util, lt = one("""SELECT COUNT(*), MIN(QuarterEnd), MIN(BankKey), MIN(DirectUtilisation),
        MIN(TotalUtilisation), MIN(LookThrough_CHF) FROM v_lookthrough_breaches""")
    r.update(lookthrough_breaches=n, lookthrough_breach_quarter=qe.isoformat(), lookthrough_breach_bank=bank,
             lookthrough_breach_direct_util=d_util, lookthrough_breach_total_util=t_util,
             lookthrough_breach_chf=lt)
    r["max_nonbank_issuer_chf"] = one("SELECT MAX(Exposure_CHF) FROM v_issuer_concentration")[0]
    return r

def main():
    con = connect()
    sql = compute(con)
    failed = 0
    print(f"{'Figure':34s} {'README':>14s} {'SQL':>14s}  ")
    for key, (expected, tol, fmt) in EXPECTED.items():
        ok = matches(sql[key], expected, tol)
        failed += not ok
        show = lambda v: fmt.format(v) if not isinstance(v, str) else v
        print(f"{key:34s} {show(expected):>14s} {show(sql[key]):>14s}  {'ok' if ok else 'MISMATCH'}")

    dq = con.execute("SELECT CheckName, Failures FROM v_data_quality").fetchall()
    dq_failed = [name for name, n in dq if n]
    print(f"\nData quality: {len(dq) - len(dq_failed)} of {len(dq)} checks pass")
    for name in dq_failed:
        print(f"  FAILED: {name}")

    if "--show" in sys.argv:
        print("\nLimit-breach episodes")
        print(con.sql("SELECT * FROM v_limit_breach_episodes"))
        print(con.sql("SELECT * FROM v_bank_fee_step_changes ORDER BY FeeMonth"))
        print(con.sql("SELECT * FROM v_budget_variance_ytd"))
        print(con.sql("SELECT * FROM v_full_year_outturn"))
        print(con.sql("SELECT * FROM v_table_profile"))

    print(f"\n{'All figures match.' if not failed else f'{failed} figure(s) do not match.'}")
    sys.exit(1 if failed or dq_failed else 0)


if __name__ == "__main__":
    main()
