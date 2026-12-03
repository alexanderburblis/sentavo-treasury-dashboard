"""The BigQuery script for the Looker Studio stress page matches the data."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "sql" / "bigquery" / "stress_tables.sql"


def test_script_is_up_to_date(tmp_path):
    before = SQL.read_text()
    subprocess.run([sys.executable, str(ROOT / "src" / "bigquery_stress_sql.py")], check=True, cwd=ROOT)
    assert SQL.read_text() == before


def test_script_row_counts():
    text = SQL.read_text()
    results = text.split("CREATE OR REPLACE TABLE stress.results AS")[1].split("CREATE OR REPLACE TABLE")[0]
    path = text.split("CREATE OR REPLACE TABLE stress.path AS")[1].split("CREATE OR REPLACE TABLE")[0]
    exposure = text.split("CREATE OR REPLACE TABLE stress.exposure AS")[1].split("-- Check")[0]
    assert len(re.findall(r"^\s+\(DATE '", results, re.M)) == 40
    assert len(re.findall(r"^\s+\(DATE '", path, re.M)) == 40
    assert len(re.findall(r"^\s+\(DATE '", exposure, re.M)) == 56


def test_script_key_values():
    text = SQL.read_text()
    assert "(DATE '2026-09-30', 'Q3 2026', 7, 'Combined', 4, 368.9, 284.1, 13, 420.1, -136.0, 0, 1)" in text
    assert "'Core Bank 3', 84.03, 0.2, 7.03, 91.26, 90.0, 0.9337, 0.0022, 0.0781, 1.014, 'Over limit only after look-through'" in text
