-- FX hedging: cover against the policy corridor, carry, budget-rate protection, sensitivity and valuation.
-- Exposure is positive when the group is long the foreign currency. Hedge notionals are positive when
-- the group sells the foreign currency forward. Ratios use absolute values, so short exposures (PLN) count too.

CREATE OR REPLACE VIEW v_hedge_cover_bucket AS
SELECT c.SnapshotDate, c.Currency, c.HorizonBucket, p.BucketSort, p.MinRatio, p.TargetRatio, p.MaxRatio,
       SUM(ABS(c.Exposure_CHF))                         AS Exposure_CHF,
       SUM(ABS(c.Hedged_CHF))                           AS Hedged_CHF,
       SUM(ABS(c.Hedged_CHF)) / SUM(ABS(c.Exposure_CHF)) AS HedgeRatio
FROM FactHedgeCoverage c JOIN DimHedgePolicy p USING (HorizonBucket)
GROUP BY ALL;

CREATE OR REPLACE VIEW v_hedge_cover_group AS
SELECT SnapshotDate, HorizonBucket, BucketSort, MinRatio, TargetRatio, MaxRatio,
       SUM(Exposure_CHF) AS Exposure_CHF, SUM(Hedged_CHF) AS Hedged_CHF,
       SUM(Hedged_CHF) / SUM(Exposure_CHF) AS HedgeRatio
FROM v_hedge_cover_bucket
GROUP BY ALL;

-- Currency and bucket combinations outside the corridor at a month-end
CREATE OR REPLACE VIEW v_hedge_policy_breaches AS
SELECT *, CASE WHEN HedgeRatio < MinRatio THEN 'Under-hedged' ELSE 'Over-hedged' END AS PolicyStatus
FROM v_hedge_cover_bucket
WHERE HedgeRatio < MinRatio OR HedgeRatio > MaxRatio;

-- Coverage must tie back to the hedge book
CREATE OR REPLACE VIEW v_hedge_cover_tie_out AS
SELECT c.SnapshotDate, c.Currency, c.ExposureMonth, c.Hedged_LC,
       COALESCE(SUM(h.Notional_LC), 0) AS FromDeals_LC
FROM FactHedgeCoverage c
LEFT JOIN FactFXHedges h
  ON h.Currency = c.Currency AND h.ExposureMonth = c.ExposureMonth AND h.TradeDate <= c.SnapshotDate
GROUP BY ALL;

-- Carry: forward points paid or earned, by currency and trade year
CREATE OR REPLACE VIEW v_hedge_carry AS
SELECT Currency, YEAR(TradeDate) AS TradeYear,
       SUM(ABS(Notional_CHF))  AS Notional_CHF,
       SUM(ForwardPoints_CHF)  AS ForwardPoints_CHF
FROM FactFXHedges
GROUP BY ALL;

-- Budget rate: realised CHF value of the exposure, hedged and unhedged, against the budget rate
CREATE OR REPLACE VIEW v_hedge_budget_rate AS
WITH h AS (
    SELECT Currency, ExposureMonth,
           SUM(Notional_LC)                    AS Hedged_LC,
           SUM(Notional_LC * ContractRate)     AS HedgedValue_CHF,
           SUM(ForwardPoints_CHF)              AS ForwardPoints_CHF
    FROM FactFXHedges GROUP BY ALL)
SELECT a.ExposureMonth, YEAR(a.ExposureMonth) AS Year, a.Currency, a.Actual_LC, a.AvgSpot, b.BudgetRate,
       COALESCE(h.Hedged_LC, 0) AS Hedged_LC,
       COALESCE(h.HedgedValue_CHF, 0) + (a.Actual_LC - COALESCE(h.Hedged_LC, 0)) * a.AvgSpot AS Achieved_CHF,
       a.Actual_LC * b.BudgetRate AS Budget_CHF,
       a.Actual_LC * a.AvgSpot    AS Unhedged_CHF,
       COALESCE(h.ForwardPoints_CHF, 0) AS ForwardPoints_CHF
FROM FactFXExposureActual a
JOIN DimBudgetRate b ON b.Year = YEAR(a.ExposureMonth) AND b.Currency = a.Currency
LEFT JOIN h ON h.Currency = a.Currency AND h.ExposureMonth = a.ExposureMonth;

CREATE OR REPLACE VIEW v_hedge_budget_rate_year AS
SELECT Year, Currency,
       SUM(Achieved_CHF) - SUM(Budget_CHF)   AS HedgedVsBudget_CHF,
       SUM(Unhedged_CHF) - SUM(Budget_CHF)   AS UnhedgedVsBudget_CHF,
       SUM(Achieved_CHF) - SUM(Unhedged_CHF) AS HedgeResult_CHF,
       SUM(ForwardPoints_CHF)                AS ForwardPoints_CHF
FROM v_hedge_budget_rate
GROUP BY ALL;

-- Sensitivity: a 10% move of every currency against CHF on the next twelve months, before and after hedges
CREATE OR REPLACE VIEW v_hedge_sensitivity AS
SELECT SnapshotDate, Currency,
       SUM(Exposure_CHF)                    AS Exposure_CHF,
       SUM(Exposure_CHF - Hedged_CHF)       AS OpenPosition_CHF,
       0.10 * SUM(Exposure_CHF)             AS Impact10pctUnhedged_CHF,
       0.10 * SUM(Exposure_CHF - Hedged_CHF) AS Impact10pctHedged_CHF
FROM FactHedgeCoverage
GROUP BY ALL;

-- Mark-to-market of live hedges by bank (positive: the bank owes the group)
CREATE OR REPLACE VIEW v_hedge_mtm_bank AS
SELECT v.SnapshotDate, v.BankKey, b.BankLabel, SUM(v.MTM_CHF) AS MTM_CHF, COUNT(*) AS LiveHedges
FROM FactHedgeValuation v JOIN DimBank b USING (BankKey)
GROUP BY ALL;
