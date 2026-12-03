"""Write sql/bigquery/stress_tables.sql: the liquidity stress results as BigQuery tables.

The script creates three tables in the dataset `stress` from the CSV files in data/,
in CHF millions, for the Looker Studio page:
  results   one row per quarter-end and scenario (40 rows)
  path      liquidity by week for the next 13 weeks, plus the minimum reserve as its
            own series so the chart can draw it (520 + 104 rows)
  exposure  bank exposure against limits with the money market fund look-through (56 rows)
Run it in the BigQuery console after creating the dataset (EU location).
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "sql" / "bigquery" / "stress_tables.sql"


def lit(v):
    if pd.isna(v):
        return "NULL"
    if isinstance(v, str):
        return "'" + v.replace("'", "\\'") + "'"
    return repr(round(float(v), 4)) if isinstance(v, float) else str(int(v))


def struct_rows(df, types):
    cols = ", ".join(f"{c} {t}" for c, t in types.items())
    rows = []
    for _, r in df.iterrows():
        vals = []
        for c, t in types.items():
            v = lit(r[c])
            if t == "INT64" and v != "NULL":
                v = str(int(float(v)))
            vals.append(f"DATE {v}" if t == "DATE" and v != "NULL" else v)
        rows.append("  (" + ", ".join(vals) + ")")
    return f"UNNEST(ARRAY<STRUCT<{cols}>>[\n" + ",\n".join(rows) + "\n])"


def main():
    q = pd.read_csv(DATA / "DimStressQuarter.csv")
    sc = pd.read_csv(DATA / "DimStressScenario.csv")
    banks = pd.read_csv(DATA / "DimBank.csv")[["BankKey", "BankLabel"]]

    t = (pd.read_csv(DATA / "FactStressTest.csv")
         .merge(q[["QuarterEnd", "QuarterLabel", "QuarterSort"]])
         .merge(sc[["ScenarioKey", "ScenarioName", "ScenarioSort"]]))
    res = pd.DataFrame({
        "QuarterEnd": t.QuarterEnd, "Quarter": t.QuarterLabel, "QuarterSort": t.QuarterSort,
        "Scenario": t.ScenarioName, "ScenarioSort": t.ScenarioSort,
        "OpeningLiquidity_CHFm": (t.OpeningLiquidity_CHF / 1e6).round(1),
        "LowPoint_CHFm": (t.LowPoint_CHF / 1e6).round(1), "LowPointWeek": t.LowPointWeek,
        "MinReserve_CHFm": (t.MinReserve_CHF / 1e6).round(1),
        "Headroom_CHFm": (t.Headroom_CHF / 1e6).round(1),
        "FirstWeekBelowReserve": t.FirstWeekBelowReserve,
        "BelowReserve": (t.Headroom_CHF < 0).astype(int),
    }).sort_values(["QuarterSort", "ScenarioSort"])

    p = (pd.read_csv(DATA / "FactStressPath.csv")
         .merge(q[["QuarterEnd", "QuarterLabel"]])
         .merge(sc[["ScenarioKey", "ScenarioName", "ScenarioSort"]])
         .sort_values(["QuarterEnd", "ScenarioSort", "Week"]))
    paths = (p.groupby(["QuarterEnd", "QuarterLabel", "ScenarioName", "ScenarioSort"])
             .agg(Liq=("Liquidity_CHF", lambda s: "[" + ", ".join(f"{v / 1e6:.1f}" for v in s) + "]"),
                  Reserve=("Reserve_CHF", "first"))
             .reset_index())

    e = (pd.read_csv(DATA / "FactCounterpartyExposure.csv")
         .merge(q[["QuarterEnd", "QuarterLabel", "QuarterSort"]]).merge(banks))
    exp = pd.DataFrame({
        "QuarterEnd": e.QuarterEnd, "Quarter": e.QuarterLabel, "QuarterSort": e.QuarterSort,
        "Bank": e.BankLabel,
        "Direct_CHFm": (e.Direct_CHF / 1e6).round(2), "HedgeMTM_CHFm": (e.PositiveMTM_CHF / 1e6).round(2),
        "LookThrough_CHFm": (e.LookThrough_CHF / 1e6).round(2), "Total_CHFm": (e.Total_CHF / 1e6).round(2),
        "Limit_CHFm": (e.Limit_CHF / 1e6).round(1),
        "DirectShare": (e.Direct_CHF / e.Limit_CHF).round(4),
        "HedgeMTMShare": (e.PositiveMTM_CHF / e.Limit_CHF).round(4),
        "LookThroughShare": (e.LookThrough_CHF / e.Limit_CHF).round(4),
        "TotalUse": e.TotalUtilisation, "Status": e.Status,
    }).sort_values(["QuarterSort", "Bank"])

    res_types = {"QuarterEnd": "DATE", "Quarter": "STRING", "QuarterSort": "INT64", "Scenario": "STRING",
                 "ScenarioSort": "INT64", "OpeningLiquidity_CHFm": "FLOAT64", "LowPoint_CHFm": "FLOAT64",
                 "LowPointWeek": "INT64", "MinReserve_CHFm": "FLOAT64", "Headroom_CHFm": "FLOAT64",
                 "FirstWeekBelowReserve": "INT64", "BelowReserve": "INT64"}
    exp_types = {"QuarterEnd": "DATE", "Quarter": "STRING", "QuarterSort": "INT64", "Bank": "STRING",
                 "Direct_CHFm": "FLOAT64", "HedgeMTM_CHFm": "FLOAT64", "LookThrough_CHFm": "FLOAT64",
                 "Total_CHFm": "FLOAT64", "Limit_CHFm": "FLOAT64", "DirectShare": "FLOAT64",
                 "HedgeMTMShare": "FLOAT64", "LookThroughShare": "FLOAT64", "TotalUse": "FLOAT64",
                 "Status": "STRING"}

    path_rows = ",\n".join(
        f"  (DATE '{r.QuarterEnd}', '{r.QuarterLabel}', '{r.ScenarioName}', {r.ScenarioSort}, "
        f"{r.Reserve / 1e6:.1f}, {r.Liq})" for r in paths.itertuples())

    sql = f"""-- Liquidity stress test tables for the Looker Studio page (dataset `stress`, EU location).
-- Written by src/bigquery_stress_sql.py from the CSV files in data/. Amounts in CHF millions.

CREATE OR REPLACE TABLE stress.results AS
SELECT * FROM {struct_rows(res, res_types)};

CREATE OR REPLACE TABLE stress.path AS
SELECT r.QuarterEnd, r.Quarter, r.Scenario, r.ScenarioSort, w + 1 AS Week,
       liquidity AS Liquidity_CHFm, r.Reserve_CHFm
FROM UNNEST(ARRAY<STRUCT<QuarterEnd DATE, Quarter STRING, Scenario STRING, ScenarioSort INT64,
                         Reserve_CHFm FLOAT64, Liquidity ARRAY<FLOAT64>>>[
{path_rows}
]) AS r, UNNEST(r.Liquidity) AS liquidity WITH OFFSET AS w;

-- The minimum reserve as a sixth series, one row per quarter-end and week.
CREATE OR REPLACE TABLE stress.path AS
SELECT * FROM stress.path
UNION ALL
SELECT DISTINCT QuarterEnd, Quarter, 'Minimum reserve', 5, Week, Reserve_CHFm, Reserve_CHFm
FROM stress.path;

CREATE OR REPLACE TABLE stress.exposure AS
SELECT * FROM {struct_rows(exp, exp_types)};

-- Check: 40 tests, 14 below the reserve, combined headroom in Q3 2026 of CHF -136.0m,
-- lowest point CHF 265.3m, 624 path rows (520 + 104 reserve), Core Bank 3 at 101.4% of its limit in Q1 2025 after the look-through.
SELECT
  (SELECT COUNT(*) FROM stress.results) AS tests,
  (SELECT SUM(BelowReserve) FROM stress.results) AS below_reserve,
  (SELECT Headroom_CHFm FROM stress.results WHERE Quarter = 'Q3 2026' AND Scenario = 'Combined') AS combined_q3_2026,
  (SELECT MIN(LowPoint_CHFm) FROM stress.results) AS lowest_point,
  (SELECT COUNT(*) FROM stress.path) AS path_rows_with_reserve,
  (SELECT ROUND(TotalUse * 100, 1) FROM stress.exposure WHERE Quarter = 'Q1 2025' AND Bank = 'Core Bank 3') AS core_bank_3_q1_2025;
"""
    OUT.write_text(sql)
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
