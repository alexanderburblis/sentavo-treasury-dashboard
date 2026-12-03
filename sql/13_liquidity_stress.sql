-- Quarterly liquidity stress test and money market fund look-through
-- Rebuilds the stress results from the buffer and path tables, and ties every
-- input back to its source: positions, term deposits, the facility and the hedge book.

-- Results with scenario names, in display order
CREATE OR REPLACE VIEW v_stress_results AS
SELECT t.QuarterEnd, t.TestDate, s.ScenarioSort, t.ScenarioKey, s.ScenarioName, t.FailedBankKey,
       t.OpeningLiquidity_CHF, t.LowPoint_CHF, t.LowPointWeek, t.MinReserve_CHF, t.Headroom_CHF,
       t.CoverRatio, t.FirstWeekBelowReserve, t.Result
FROM FactStressTest t JOIN DimStressScenario s USING (ScenarioKey);

-- Opening liquidity rebuilt from the buffer: everything available in week 0 after stress
CREATE OR REPLACE VIEW v_stress_opening_rebuilt AS
SELECT b.QuarterEnd, b.ScenarioKey, SUM(b.Stressed_CHF) AS Opening_CHF
FROM FactStressBuffer b WHERE b.AvailableWeek = 0
GROUP BY ALL;

-- Weekly path rebuilt as a running sum: opening + releases + inflows + outflows
CREATE OR REPLACE VIEW v_stress_path_rebuilt AS
SELECT p.QuarterEnd, p.ScenarioKey, p.Week, p.Liquidity_CHF,
       o.Opening_CHF + SUM(p.Releases_CHF + p.Inflows_CHF + p.Outflows_CHF)
           OVER (PARTITION BY p.QuarterEnd, p.ScenarioKey ORDER BY p.Week) AS Rebuilt_CHF
FROM FactStressPath p JOIN v_stress_opening_rebuilt o USING (QuarterEnd, ScenarioKey);

-- Low point and first week under the reserve, rebuilt from the path (week 0 = opening)
CREATE OR REPLACE VIEW v_stress_low_rebuilt AS
WITH pts AS (
    SELECT QuarterEnd, ScenarioKey, 0 AS Week, Opening_CHF AS Liquidity_CHF FROM v_stress_opening_rebuilt
    UNION ALL
    SELECT QuarterEnd, ScenarioKey, Week, Liquidity_CHF FROM FactStressPath)
SELECT p.QuarterEnd, p.ScenarioKey,
       MIN(p.Liquidity_CHF) AS LowPoint_CHF,
       ARG_MIN(p.Week, p.Liquidity_CHF) AS LowPointWeek,
       MIN(CASE WHEN p.Liquidity_CHF < t.MinReserve_CHF THEN p.Week END) AS FirstWeekBelowReserve
FROM pts p JOIN FactStressTest t USING (QuarterEnd, ScenarioKey)
GROUP BY ALL;

-- Base-case buffer tied back to its sources on the test date
CREATE OR REPLACE VIEW v_stress_buffer_tie_out AS
WITH t AS (SELECT DISTINCT QuarterEnd, TestDate FROM FactStressTest),
pos AS (
    SELECT t.QuarterEnd, SUM(p.Balance_CHF) AS Positions_CHF
    FROM t JOIN FactLiquidityPosition p ON p.Date = t.TestDate
    WHERE p.Instrument <> 'Term deposit' GROUP BY ALL),
dep AS (
    SELECT t.QuarterEnd, SUM(d.Principal_LC * r.CHF_per_unit) AS Deposits_CHF
    FROM t JOIN FactTermDeposits d ON d.StartDate <= t.TestDate AND d.MaturityDate > t.TestDate
    JOIN MarketFXRates r ON r.CurrencyCode = d.Currency AND r.Date = t.TestDate
    GROUP BY ALL),
fac AS (
    SELECT t.QuarterEnd, u.Available_CHF FROM t JOIN FactFacilityUtilisation u ON u.Date = t.TestDate),
buf AS (
    SELECT QuarterEnd, SUM(Amount_CHF) AS Buffer_CHF FROM FactStressBuffer WHERE ScenarioKey = 'S0' GROUP BY ALL)
SELECT buf.QuarterEnd, buf.Buffer_CHF, pos.Positions_CHF + dep.Deposits_CHF + fac.Available_CHF AS Sources_CHF
FROM buf JOIN pos USING (QuarterEnd) JOIN dep USING (QuarterEnd) JOIN fac USING (QuarterEnd);

-- Counterparty exposure rebuilt: direct from positions, MTM from the hedge book, look-through from the funds
CREATE OR REPLACE VIEW v_counterparty_rebuilt AS
WITH t AS (SELECT DISTINCT QuarterEnd, TestDate FROM FactCounterpartyExposure),
direct AS (
    SELECT t.QuarterEnd, p.BankKey, SUM(p.Balance_CHF) AS Direct_CHF
    FROM t JOIN FactLiquidityPosition p ON p.Date = t.TestDate
    WHERE p.CounterpartyType = 'Bank' GROUP BY ALL),
mtm AS (
    SELECT t.QuarterEnd, v.BankKey, SUM(GREATEST(v.MTM_CHF, 0)) AS MTM_CHF
    FROM t JOIN FactHedgeValuation v ON v.SnapshotDate = t.QuarterEnd GROUP BY ALL),
lt AS (
    SELECT l.QuarterEnd, i.LinkedBankKey AS BankKey, SUM(l.Exposure_CHF) AS LookThrough_CHF
    FROM FactMMFLookThrough l JOIN DimIssuer i USING (IssuerKey)
    WHERE i.LinkedBankKey IS NOT NULL GROUP BY ALL)
SELECT c.QuarterEnd, c.BankKey, b.BankLabel, c.Limit_CHF,
       c.Direct_CHF, COALESCE(direct.Direct_CHF, 0) AS DirectRebuilt_CHF,
       c.PositiveMTM_CHF, COALESCE(mtm.MTM_CHF, 0) AS MTMRebuilt_CHF,
       c.LookThrough_CHF, COALESCE(lt.LookThrough_CHF, 0) AS LookThroughRebuilt_CHF,
       c.Total_CHF, c.DirectUtilisation, c.TotalUtilisation, c.Status
FROM FactCounterpartyExposure c JOIN DimBank b USING (BankKey)
LEFT JOIN direct USING (QuarterEnd, BankKey)
LEFT JOIN mtm USING (QuarterEnd, BankKey)
LEFT JOIN lt USING (QuarterEnd, BankKey);

-- Banks inside their limit on deposits and MTM, but over it once the funds are looked through
CREATE OR REPLACE VIEW v_lookthrough_breaches AS
SELECT QuarterEnd, BankKey, BankLabel, Limit_CHF, Direct_CHF + PositiveMTM_CHF AS WithoutLookThrough_CHF,
       LookThrough_CHF, Total_CHF, DirectUtilisation, TotalUtilisation
FROM v_counterparty_rebuilt
WHERE Direct_CHF + PositiveMTM_CHF <= Limit_CHF AND Total_CHF > Limit_CHF;

-- Largest single non-bank issuer across all funds against the policy limit
CREATE OR REPLACE VIEW v_issuer_concentration AS
SELECT l.QuarterEnd, i.IssuerKey, i.IssuerName, i.IssuerType, SUM(l.Exposure_CHF) AS Exposure_CHF,
       (SELECT NonBankIssuerLimit_CHF FROM DimLiquidityPolicy) AS Limit_CHF
FROM FactMMFLookThrough l JOIN DimIssuer i USING (IssuerKey)
WHERE i.IssuerType = 'Corporate'
GROUP BY ALL;

-- Fund weights add up to 100% for every fund and quarter
CREATE OR REPLACE VIEW v_lookthrough_weights AS
SELECT QuarterEnd, FundKey, SUM(Share) AS TotalShare FROM FactMMFLookThrough GROUP BY ALL;
