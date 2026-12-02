-- Revolving credit facility: guarantee usage against the sublimit, and the quarterly covenant tests.

-- Guarantees outstanding at each quarter-end, valued at that day's FX rate
CREATE OR REPLACE VIEW v_guarantee_usage AS
WITH q AS (SELECT DISTINCT TestDate FROM FactCovenantTest)
SELECT q.TestDate,
       SUM(g.Amount_LC * COALESCE(r.CHF_per_unit, 1.0)) AS Outstanding_CHF,
       COUNT(g.GuaranteeID)                              AS Guarantees,
       MAX(f.GuaranteeSublimit_CHF)                      AS Sublimit_CHF,
       SUM(g.Amount_LC * COALESCE(r.CHF_per_unit, 1.0)) / MAX(f.GuaranteeSublimit_CHF) AS SublimitUsage,
       MAX(f.Commitment_CHF)                             AS Commitment_CHF
FROM q
JOIN FactGuarantees g ON g.IssueDate <= q.TestDate AND g.ExpiryDate > q.TestDate
JOIN DimFacility f USING (FacilityKey)
LEFT JOIN MarketFXRates r ON r.Date = q.TestDate AND r.CurrencyCode = g.Currency
GROUP BY q.TestDate;

CREATE OR REPLACE VIEW v_covenant_headroom AS
SELECT QuarterEnd, TestDate, Leverage, MaxLeverage, EquityRatio, MinEquityRatio,
       MaxLeverage - Leverage                          AS LeverageHeadroom,
       EquityRatio - MinEquityRatio                    AS EquityRatioHeadroom,
       1 - NetDebt_CHF / (MaxLeverage * LTM_EBITDA_CHF) AS EbitdaDropToBreach,
       Translation_CHF, Dividend_CHF, Cash_CHF, NetDebt_CHF, LTM_EBITDA_CHF
FROM FactCovenantTest;

-- Covenant cash must equal the liquidity position on the test date
CREATE OR REPLACE VIEW v_covenant_cash_tie_out AS
SELECT c.TestDate, c.Cash_CHF, SUM(l.Balance_CHF) AS Liquidity_CHF
FROM FactCovenantTest c JOIN FactLiquidityPosition l ON l.Date = c.TestDate
GROUP BY ALL;
