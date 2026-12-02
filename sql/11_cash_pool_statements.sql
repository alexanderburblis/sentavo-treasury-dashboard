-- Cash pool and intercompany positions, and the bank statement monitor.

-- Each participant's intercompany balance must equal its opening position plus every sweep to date
CREATE OR REPLACE VIEW v_ic_tie_out AS
SELECT i.Date, i.PoolAccountID, i.ICBalance_LC,
       p.OpeningICBalance_LC + SUM(s.Sweep_LC) OVER (PARTITION BY s.PoolAccountID ORDER BY s.Date) AS FromSweeps_LC
FROM FactICBalance i
JOIN FactPoolSweeps s USING (Date, PoolAccountID)
JOIN DimPoolAccount p USING (PoolAccountID);

-- Intercompany position on the last date against each participant's borrowing limit
CREATE OR REPLACE VIEW v_ic_position AS
SELECT i.PoolAccountID, i.EntityKey, i.Currency, i.ICBalance_LC, i.ICBalance_CHF, p.ICBorrowingLimit_LC,
       CASE WHEN i.ICBalance_LC < -p.ICBorrowingLimit_LC THEN 'Over borrowing limit'
            WHEN i.ICBalance_LC < 0 THEN 'Borrowing within limit' ELSE 'Lending to the pool' END AS Status
FROM FactICBalance i JOIN DimPoolAccount p USING (PoolAccountID)
WHERE i.Date = (SELECT MAX(Date) FROM FactICBalance);

-- Days a participant was borrowing more than its limit, as episodes (gaps and islands)
CREATE OR REPLACE VIEW v_ic_limit_breaches AS
WITH d AS (
    SELECT i.Date, i.PoolAccountID, i.EntityKey, i.ICBalance_LC, p.ICBorrowingLimit_LC,
           i.ICBalance_LC < -p.ICBorrowingLimit_LC AS Over
    FROM FactICBalance i JOIN DimPoolAccount p USING (PoolAccountID)),
p AS (
    SELECT *, COALESCE(LAG(Over) OVER (PARTITION BY PoolAccountID ORDER BY Date), FALSE) AS PrevOver FROM d),
s AS (
    SELECT *, SUM(CASE WHEN Over AND NOT PrevOver THEN 1 ELSE 0 END)
              OVER (PARTITION BY PoolAccountID ORDER BY Date) AS Episode
    FROM p)
SELECT PoolAccountID, EntityKey, Episode, MIN(Date) AS FirstDay, MAX(Date) AS LastDay,
       COUNT(*) AS BusinessDays, MIN(ICBalance_LC) AS LowestBalance_LC, MAX(ICBorrowingLimit_LC) AS Limit_LC
FROM s
WHERE Over
GROUP BY PoolAccountID, EntityKey, Episode;

-- Header account: the pool's net position is the sum of the participants' positions
CREATE OR REPLACE VIEW v_pool_header_daily AS
SELECT i.Date, p.Pool, p.Currency, SUM(i.ICBalance_LC) AS NetFromParticipants_LC, SUM(i.ICBalance_CHF) AS NetFromParticipants_CHF
FROM FactICBalance i JOIN DimPoolAccount p USING (PoolAccountID)
GROUP BY ALL;

CREATE OR REPLACE VIEW v_ic_interest_year AS
SELECT YEAR(Month) AS Year, PoolAccountID, EntityKey, Currency, SUM(Interest_LC) AS Interest_LC, SUM(Interest_CHF) AS Interest_CHF
FROM FactICInterest GROUP BY ALL;

-- Statement monitor: on-time share by bank
CREATE OR REPLACE VIEW v_statement_kpis AS
SELECT a.BankKey, b.BankLabel, COUNT(*) AS Statements,
       AVG(CASE WHEN s.Status = 'On time' THEN 1.0 ELSE 0.0 END) AS OnTimeShare,
       SUM(CASE WHEN s.Status <> 'On time' THEN 1 ELSE 0 END) AS Late,
       MAX(s.MinutesLate) AS WorstMinutesLate
FROM FactStatementArrival s JOIN DimBankAccount a USING (AccountID) JOIN DimBank b ON b.BankKey = a.BankKey
GROUP BY ALL;

-- Runs of three or more consecutive late statements on one account: an outage, not a one-off delay
CREATE OR REPLACE VIEW v_statement_outages AS
WITH s AS (
    SELECT AccountID, BankKey, StatementDate, Status <> 'On time' AS Late,
           ROW_NUMBER() OVER (PARTITION BY AccountID ORDER BY StatementDate) AS rn
    FROM FactStatementArrival),
g AS (
    SELECT *, rn - ROW_NUMBER() OVER (PARTITION BY AccountID, Late ORDER BY StatementDate) AS grp FROM s)
SELECT AccountID, BankKey, MIN(StatementDate) AS FirstStatement, MAX(StatementDate) AS LastStatement,
       COUNT(*) AS StatementsLate
FROM g WHERE Late
GROUP BY AccountID, BankKey, grp
HAVING COUNT(*) >= 3;

-- The 07:00 position built from the statements received, against the actual balance
CREATE OR REPLACE VIEW v_position_gap_daily AS
SELECT PositionDate, SUM(Reported_CHF) AS Reported_CHF, SUM(Actual_CHF) AS Actual_CHF,
       SUM(Reported_CHF) - SUM(Actual_CHF) AS Gap_CHF, SUM(CASE WHEN Stale THEN 1 ELSE 0 END) AS StaleAccounts
FROM FactReportedPosition GROUP BY PositionDate;

CREATE OR REPLACE VIEW v_position_gap_bank AS
SELECT PositionDate, BankKey, SUM(Reported_CHF) - SUM(Actual_CHF) AS Gap_CHF,
       SUM(CASE WHEN Stale THEN 1 ELSE 0 END) AS StaleAccounts
FROM FactReportedPosition GROUP BY ALL;
