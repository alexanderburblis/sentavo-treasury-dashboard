-- Bank access (mandates and eBanking), new-entity onboarding and the treasury control matrix.

-- Mandate lines of people who have left, still valid on the last date
CREATE OR REPLACE VIEW v_leaver_mandates AS
WITH lastday AS (SELECT MAX(StatementDate) AS AsOf FROM FactStatementArrival)
SELECT s.MandateLineID, s.AccountID, a.EntityKey, a.BankKey, b.BankLabel, a.Currency, a.Instrument,
       p.PersonID, p.Name, p.Role, p.LeaveDate, s.SigningRight,
       DATE_DIFF('day', p.LeaveDate, l.AsOf) AS DaysSinceLeaving
FROM FactSignatory s
JOIN DimPerson p USING (PersonID)
JOIN DimBankAccount a USING (AccountID)
JOIN DimBank b ON b.BankKey = a.BankKey
CROSS JOIN lastday l
WHERE p.LeaveDate IS NOT NULL AND p.LeaveDate <= l.AsOf AND (s.ValidTo IS NULL OR s.ValidTo > l.AsOf);

-- How fast each leaver's access was removed
CREATE OR REPLACE VIEW v_leaver_removal AS
SELECT p.PersonID, p.Name, p.LeaveDate,
       (SELECT MAX(e.ActiveTo) FROM FactEBankingUser e WHERE e.PersonID = p.PersonID) AS EBankingRemoved,
       (SELECT COUNT(*) FROM FactSignatory s WHERE s.PersonID = p.PersonID) AS MandateLines,
       (SELECT COUNT(*) FROM FactSignatory s WHERE s.PersonID = p.PersonID AND s.ValidTo IS NULL) AS MandateLinesStillValid
FROM DimPerson p WHERE p.LeaveDate IS NOT NULL;

-- Segregation of duties: anyone who can both create and approve at one bank on the last date
CREATE OR REPLACE VIEW v_ebanking_sod AS
WITH lastday AS (SELECT MAX(StatementDate) AS AsOf FROM FactStatementArrival)
SELECT e.BankKey, e.PersonID, COUNT(DISTINCT e.Rights) AS RightTypes
FROM FactEBankingUser e CROSS JOIN lastday l
WHERE e.ActiveFrom <= l.AsOf AND (e.ActiveTo IS NULL OR e.ActiveTo > l.AsOf)
GROUP BY ALL HAVING COUNT(DISTINCT e.Rights) > 1;

-- Onboarding: where each new entity stands
CREATE OR REPLACE VIEW v_onboarding_status AS
SELECT NewEntityKey, NewEntityName, Country, Currency, BankKey,
       COUNT(*) FILTER (WHERE Status = 'Done') AS StepsDone, COUNT(*) AS Steps,
       MIN(Step) FILTER (WHERE StepNo = (SELECT MIN(o2.StepNo) FROM FactOnboarding o2
                                         WHERE o2.NewEntityKey = o.NewEntityKey AND o2.Status = 'Open')) AS NextStep,
       MAX(DaysLate) AS MaxDaysLate
FROM FactOnboarding o GROUP BY ALL;

-- Control results by quarter, with the control description
CREATE OR REPLACE VIEW v_control_results AS
SELECT t.QuarterEnd, t.ControlID, c.Area, c.Description, c.KeyControl, c.TestBasis, t.Exceptions, t.Result, t.RemediationDue
FROM FactControlTest t JOIN DimControl c USING (ControlID);

CREATE OR REPLACE VIEW v_control_summary AS
SELECT QuarterEnd, COUNT(*) AS Tested, SUM(CASE WHEN Result = 'Exception' THEN 1 ELSE 0 END) AS WithExceptions,
       SUM(CASE WHEN Result = 'Exception' AND KeyControl = 'Yes' THEN 1 ELSE 0 END) AS KeyWithExceptions
FROM v_control_results GROUP BY QuarterEnd;

-- Evidence recomputed independently for the data-tested controls, by quarter
CREATE OR REPLACE VIEW v_control_evidence AS
WITH q AS (SELECT DISTINCT QuarterEnd, QuarterEnd - INTERVAL 3 MONTH AS QuarterStart FROM FactControlTest),
tc05 AS (
    SELECT q.QuarterEnd, COUNT(s.MandateLineID) AS n
    FROM q LEFT JOIN (FactSignatory s JOIN DimPerson p USING (PersonID))
      ON p.LeaveDate IS NOT NULL
     AND q.QuarterEnd > CAST(p.LeaveDate + INTERVAL 14 DAY AS DATE)
     AND (s.ValidTo IS NULL OR s.ValidTo > CAST(p.LeaveDate + INTERVAL 14 DAY AS DATE))
    GROUP BY q.QuarterEnd),
tc07 AS (
    SELECT q.QuarterEnd, COUNT(DISTINCT i.PoolAccountID) FILTER (WHERE i.ICBalance_LC < -p.ICBorrowingLimit_LC) AS n
    FROM q LEFT JOIN FactICBalance i ON i.Date > q.QuarterStart AND i.Date <= q.QuarterEnd
    LEFT JOIN DimPoolAccount p USING (PoolAccountID)
    GROUP BY q.QuarterEnd),
tc12 AS (
    SELECT q.QuarterEnd, COUNT(DISTINCT e.Date) FILTER (WHERE e.Utilisation > 1) AS n
    FROM q LEFT JOIN v_bank_exposure_daily e ON e.Date > q.QuarterStart AND e.Date <= q.QuarterEnd
    GROUP BY q.QuarterEnd),
tc01 AS (
    SELECT q.QuarterEnd, COUNT(o.AccountID) AS n
    FROM q LEFT JOIN v_statement_outages o ON o.FirstStatement > q.QuarterStart AND o.FirstStatement <= q.QuarterEnd
    GROUP BY q.QuarterEnd)
SELECT 'TC-05' AS ControlID, QuarterEnd, n AS Exceptions FROM tc05
UNION ALL SELECT 'TC-07', QuarterEnd, n FROM tc07
UNION ALL SELECT 'TC-12', QuarterEnd, n FROM tc12
UNION ALL SELECT 'TC-01', QuarterEnd, n FROM tc01;
