-- BigQuery (Google SQL): the facility module loaded into dataset `facility`.
-- Tables are loaded from the CSV files in data/ with schema auto-detect:
--   DimFacility, DimFacilityLender, FactFacilityDrawings,
--   FactFacilityUtilisation, FactGuarantees, FactCovenantTest.
-- The two views below feed the Data Studio page
-- (report/screenshots/14_bigquery_data_studio_facility.png).

-- One row: facility use on the last day and the latest covenant test.
CREATE OR REPLACE VIEW facility.v_facility_snapshot AS
SELECT
  u.Date AS AsOfDate,
  u.Drawn_CHF,
  u.Guarantees_CHF,
  u.Available_CHF,
  u.Utilisation,
  u.SublimitUsage,
  c.QuarterEnd,
  c.NetLeverage,
  c.MaxNetLeverage,
  c.LeverageHeadroom,
  c.InterestCover,
  c.MinInterestCover
FROM facility.FactFacilityUtilisation AS u
CROSS JOIN (
  SELECT * FROM facility.FactCovenantTest ORDER BY QuarterEnd DESC LIMIT 1
) AS c
WHERE u.Date = (SELECT MAX(Date) FROM facility.FactFacilityUtilisation);

-- Guarantees outstanding on the last day that expire within 90 days.
CREATE OR REPLACE VIEW facility.v_guarantees_due AS
SELECT
  g.GuaranteeID,
  g.GuaranteeType,
  g.EntityKey,
  g.Beneficiary,
  g.Currency,
  g.Amount_LC,
  g.ExpiryDate,
  DATE_DIFF(g.ExpiryDate, a.d, DAY) AS DaysLeft,
  g.RenewalRequested
FROM facility.FactGuarantees AS g
CROSS JOIN (SELECT MAX(Date) AS d FROM facility.FactFacilityUtilisation) AS a
WHERE g.IssueDate <= a.d
  AND g.ExpiryDate > a.d
  AND DATE_DIFF(g.ExpiryDate, a.d, DAY) <= 90;

-- Check against the tested figures (src/expected_figures.py):
-- 522 utilisation rows, peak utilisation 0.836, peak net leverage 2.12,
-- as of 30 Sep 2026 drawn 160.0m, available 159.9m, net leverage 1.68,
-- 11 guarantees due within 90 days, 2 of them without a renewal request.
SELECT
  (SELECT COUNT(*) FROM facility.FactFacilityUtilisation) AS util_rows,
  (SELECT MAX(Utilisation) FROM facility.FactFacilityUtilisation) AS peak_util,
  (SELECT MAX(NetLeverage) FROM facility.FactCovenantTest) AS peak_leverage,
  (SELECT COUNT(*) FROM facility.v_guarantees_due) AS due_90d,
  (SELECT COUNTIF(RenewalRequested = 'No') FROM facility.v_guarantees_due) AS no_renewal,
  s.Drawn_CHF, s.Available_CHF, s.NetLeverage
FROM facility.v_facility_snapshot AS s;
