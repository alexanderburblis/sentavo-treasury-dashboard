-- Revolving credit facility: utilisation and headroom, the quarterly covenant pack and the guarantee register.

-- Facility position at each quarter-end (covenant test date)
CREATE OR REPLACE VIEW v_facility_quarter AS
SELECT c.QuarterEnd, u.Date AS TestDate, u.Drawn_CHF, u.Guarantees_CHF, u.Utilised_CHF, u.Available_CHF,
       u.Utilisation, u.SublimitUsage, f.Commitment_CHF, f.GuaranteeSublimit_CHF
FROM FactCovenantTest c
JOIN FactFacilityUtilisation u ON u.Date = c.TestDate
JOIN DimFacility f USING (FacilityKey);

-- The covenant pack as it would go to the lenders: each ratio, its limit, headroom and status
CREATE OR REPLACE VIEW v_covenant_pack AS
SELECT QuarterEnd, TestDate, LTM_EBITDA_CHF, NetDebt_CHF, LTM_NetInterest_CHF,
       NetLeverage, MaxNetLeverage, 1 - NetLeverage / MaxNetLeverage            AS LeverageHeadroom,
       InterestCover, MinInterestCover, InterestCover / MinInterestCover - 1   AS InterestCoverHeadroom,
       EquityRatio, MinEquityRatio, EquityRatio - MinEquityRatio               AS EquityRatioHeadroom,
       1 - NetDebt_CHF / (MaxNetLeverage * LTM_EBITDA_CHF)                     AS EbitdaBuffer,
       CASE WHEN NetLeverage <= MaxNetLeverage AND InterestCover >= MinInterestCover
                 AND EquityRatio >= MinEquityRatio THEN 'Compliant' ELSE 'Breach' END AS Compliance,
       Translation_CHF, Dividend_CHF, NetIncome_CHF, Cash_CHF, RCFDrawn_CHF
FROM FactCovenantTest;

-- Net interest in the pack must rebuild from its parts
CREATE OR REPLACE VIEW v_covenant_interest_tie_out AS
SELECT QuarterEnd, LTM_NetInterest_CHF,
       LTM_BondInterest_CHF + LTM_TermLoanInterest_CHF + LTM_LeaseInterest_CHF + LTM_RCFInterest_CHF
         + LTM_CommitmentFee_CHF - LTM_InterestIncome_CHF AS Rebuilt_CHF
FROM FactCovenantTest;

-- Cash in the pack must equal the liquidity position, and RCF drawn must equal the drawings outstanding
CREATE OR REPLACE VIEW v_covenant_cash_tie_out AS
SELECT c.TestDate, c.Cash_CHF, SUM(l.Balance_CHF) AS Liquidity_CHF
FROM FactCovenantTest c JOIN FactLiquidityPosition l ON l.Date = c.TestDate
GROUP BY ALL;

CREATE OR REPLACE VIEW v_drawn_tie_out AS
SELECT u.Date, u.Drawn_CHF,
       COALESCE(SUM(d.Amount_CHF) FILTER (WHERE d.DrawDate <= u.Date AND d.MaturityDate > u.Date), 0) AS FromDrawings_CHF
FROM FactFacilityUtilisation u CROSS JOIN FactFacilityDrawings d
GROUP BY ALL;

-- Guarantee register on the last date: days to expiry, bucket and whether a renewal is in hand
CREATE OR REPLACE VIEW v_guarantee_register AS
WITH lastday AS (SELECT MAX(Date) AS AsOf FROM FactFacilityUtilisation)
SELECT g.*, r.CHF_per_unit * g.Amount_LC AS Amount_CHF,
       DATE_DIFF('day', a.AsOf, g.ExpiryDate) AS DaysToExpiry,
       CASE WHEN DATE_DIFF('day', a.AsOf, g.ExpiryDate) <= 30 THEN '0–30 days'
            WHEN DATE_DIFF('day', a.AsOf, g.ExpiryDate) <= 90 THEN '31–90 days'
            WHEN DATE_DIFF('day', a.AsOf, g.ExpiryDate) <= 180 THEN '91–180 days'
            ELSE 'Over 180 days' END AS ExpiryBucket
FROM FactGuarantees g, lastday a
JOIN MarketFXRates r ON r.Date = a.AsOf
WHERE r.CurrencyCode = g.Currency AND g.IssueDate <= a.AsOf AND g.ExpiryDate > a.AsOf;

-- Guarantees that expire within 90 days and have no renewal request: the follow-up list
CREATE OR REPLACE VIEW v_guarantee_actions AS
SELECT GuaranteeID, EntityKey, BankKey, GuaranteeType, Beneficiary, Currency, Amount_LC, Amount_CHF,
       ExpiryDate, DaysToExpiry
FROM v_guarantee_register
WHERE DaysToExpiry <= 90 AND RenewalRequested = 'No'
ORDER BY ExpiryDate;

-- Each lender's position: pro-rata share of the drawn loans plus the guarantees it has issued
CREATE OR REPLACE VIEW v_lender_position AS
WITH last AS (SELECT * FROM FactFacilityUtilisation ORDER BY Date DESC LIMIT 1),
     g AS (SELECT BankKey, SUM(Amount_CHF) AS Guarantees_CHF FROM v_guarantee_register GROUP BY BankKey)
SELECT l.BankKey, b.BankLabel, l.Share, l.Commitment_CHF,
       l.Share * last.Drawn_CHF AS DrawnShare_CHF, COALESCE(g.Guarantees_CHF, 0) AS Guarantees_CHF
FROM DimFacilityLender l
JOIN DimBank b USING (BankKey)
CROSS JOIN last
LEFT JOIN g USING (BankKey);
