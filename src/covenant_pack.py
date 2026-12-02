"""
Quarterly covenant pack for the lenders, written from the SQL views.

Run:  python src/covenant_pack.py               (latest quarter)
      python src/covenant_pack.py 2026-06-30    (a given quarter-end)
Out:  reports/covenant_pack_<quarter-end>.md

Every number comes from v_covenant_pack, v_facility_quarter and v_guarantee_register,
the same views the tests check against the README figures.
"""

import sys
from pathlib import Path

from run_sql_checks import ROOT, connect

chf = lambda v: f"CHF {v / 1e6:,.1f}m"


def pack(quarter=None):
    con = connect()
    q = quarter or con.execute("SELECT MAX(QuarterEnd) FROM v_covenant_pack").fetchone()[0].isoformat()
    c = con.execute("SELECT * FROM v_covenant_pack WHERE QuarterEnd = ?", [q]).df().iloc[0]
    f = con.execute("SELECT * FROM v_facility_quarter WHERE QuarterEnd = ?", [q]).df().iloc[0]
    lines = [
        f"# Covenant pack: Sentavo Industrial Group AG, quarter ended {q}",
        "",
        "Multicurrency revolving credit facility RCF-2023. All figures in CHF, from the synthetic dataset.",
        "",
        "## Covenants",
        "",
        "| Covenant | Level | Limit | Headroom | Status |",
        "|---|---|---|---|---|",
        f"| Net debt / LTM EBITDA | {c.NetLeverage:.2f}x | max {c.MaxNetLeverage:.2f}x | {c.LeverageHeadroom:.1%} | "
        f"{'Met' if c.NetLeverage <= c.MaxNetLeverage else 'Not met'} |",
        f"| LTM EBITDA / LTM net interest | {c.InterestCover:.1f}x | min {c.MinInterestCover:.1f}x | "
        f"{c.InterestCoverHeadroom:.0%} | {'Met' if c.InterestCover >= c.MinInterestCover else 'Not met'} |",
        f"| Equity ratio | {c.EquityRatio:.1%} | min {c.MinEquityRatio:.0%} | {c.EquityRatioHeadroom * 100:.1f} pp | "
        f"{'Met' if c.EquityRatio >= c.MinEquityRatio else 'Not met'} |",
        "",
        f"LTM EBITDA {chf(c.LTM_EBITDA_CHF)}, net debt {chf(c.NetDebt_CHF)} (cash {chf(c.Cash_CHF)}), "
        f"LTM net interest {chf(c.LTM_NetInterest_CHF)}. EBITDA could fall {c.EbitdaBuffer:.1%} before the "
        f"leverage covenant is breached.",
        "",
        "## Facility",
        "",
        f"- Commitment {chf(f.Commitment_CHF)}: drawn {chf(f.Drawn_CHF)}, guarantees {chf(f.Guarantees_CHF)}, "
        f"available {chf(f.Available_CHF)} ({f.Utilisation:.1%} used)",
        f"- Guarantee sublimit {chf(f.GuaranteeSublimit_CHF)}: {f.SublimitUsage:.1%} used",
        "",
    ]
    if q == con.execute("SELECT MAX(QuarterEnd) FROM v_covenant_pack").fetchone()[0].isoformat():
        acts = con.execute("SELECT * FROM v_guarantee_actions").df()
        lines += ["## Guarantees expiring within 90 days without a renewal request", ""]
        lines += [f"- {a.GuaranteeID}: {a.GuaranteeType} for {a.EntityKey}, {chf(a.Amount_CHF)}, "
                  f"expires {a.ExpiryDate.date()} ({a.DaysToExpiry} days)" for a in acts.itertuples()] or ["- None"]
        lines.append("")
    out = ROOT / "reports" / f"covenant_pack_{q}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


if __name__ == "__main__":
    print("Written to", pack(sys.argv[1] if len(sys.argv) > 1 else None))
