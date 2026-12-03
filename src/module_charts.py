"""Charts for the facility, cash pool, controls and liquidity stress sections of the README.

Drawn with matplotlib from the CSV files in data/, so anyone can regenerate them:
    python src/module_charts.py
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "report" / "screenshots"
NAVY, BLUE, ORANGE, RED, GREY = "#17365D", "#2F6FB0", "#E08A2E", "#C0392B", "#8A8F98"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titleweight": "bold", "axes.titlesize": 10,
                     "axes.titlelocation": "left"})


def read(name, dates=()):
    return pd.read_csv(DATA / f"{name}.csv", parse_dates=list(dates))


def millions(ax):
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1e6:,.0f}m"))


def facility():
    u = read("FactFacilityUtilisation", ["Date"])
    c = read("FactCovenantTest", ["QuarterEnd"])
    g = read("FactGuarantees", ["IssueDate", "ExpiryDate"])
    fac = read("DimFacility")
    commit = float(fac["Commitment_CHF"].iloc[0]) if "Commitment_CHF" in fac else 400e6
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2), gridspec_kw={"width_ratios": [1.5, 1, 1.1]})
    ax = axes[0]
    ax.stackplot(u.Date, u.Drawn_CHF, u.Guarantees_CHF, colors=[BLUE, ORANGE], labels=["Drawn", "Guarantees"])
    ax.axhline(commit, color=RED, ls="--", lw=1)
    ax.text(u.Date.iloc[-1], commit * 1.02, f"Commitment CHF {commit / 1e6:,.0f}m", color=RED, fontsize=8, ha="right")
    pk = u.loc[u.Utilisation.idxmax()]
    ax.annotate(f"Peak {pk.Utilisation:.1%}\n{pk.Date:%d %b %Y}", (pk.Date, pk.Drawn_CHF + pk.Guarantees_CHF),
                xytext=(-110, -5), textcoords="offset points", fontsize=8, arrowprops={"arrowstyle": "-", "color": GREY})
    millions(ax)
    ax.set_ylim(0, commit * 1.12)
    ax.legend(loc="upper left", bbox_to_anchor=(0, 0.88), frameon=False, fontsize=8)
    ax.set_title("Facility use, CHF")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax = axes[1]
    x = c.QuarterEnd.dt.strftime("%b %y")
    ax.plot(x, c.NetLeverage, marker="o", color=NAVY)
    ax.axhline(c.MaxNetLeverage.iloc[-1], color=RED, ls="--", lw=1)
    ax.text(0, c.MaxNetLeverage.iloc[-1] + 0.05, "Maximum 2.50x", color=RED, fontsize=8)
    for xi, v in zip(x, c.NetLeverage):
        ax.annotate(f"{v:.2f}", (xi, v), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=7.5)
    ax.set_ylim(0, 3)
    ax.set_title("Net leverage by quarter")
    ax.tick_params(axis="x", rotation=45, labelsize=7.5)
    ax = axes[2]
    d = u.Date.max()
    due = g[(g.IssueDate <= d) & (g.ExpiryDate > d) & ((g.ExpiryDate - d).dt.days <= 90)].copy()
    due["Days"] = (due.ExpiryDate - d).dt.days
    due = due.sort_values("Days", ascending=False)
    cols = [RED if r == "No" else GREY for r in due.RenewalRequested]
    ax.barh(due.GuaranteeID, due.Days, color=cols)
    for i, (dd, r) in enumerate(zip(due.Days, due.RenewalRequested)):
        ax.text(dd + 1, i, f"{dd} d" + ("  no renewal request" if r == "No" else ""), va="center", fontsize=7.5)
    ax.set_xlim(0, 120)
    ax.set_title(f"Guarantees due within 90 days ({len(due)})")
    ax.set_xlabel(f"Days to expiry from {d:%d %b %Y}")
    fig.suptitle("Credit facility and covenants: synthetic data, chart drawn by src/module_charts.py",
                 x=0.01, ha="left", fontsize=8, color=GREY)
    fig.tight_layout()
    fig.savefig(OUT / "15_facility_covenants_chart.png", dpi=130)
    plt.close(fig)


def cash_pool():
    ic = read("FactICBalance", ["Date"])
    pa = read("DimPoolAccount")
    st = read("FactStatementArrival", ["StatementDate"])
    fig, axes = plt.subplots(1, 2, figsize=(15, 4.2), gridspec_kw={"width_ratios": [1.6, 1]})
    ax = axes[0]
    eur = ic[ic.Currency == "EUR"]
    colors = {"SIG-DE01": BLUE, "SIG-FR01": RED, "SIG-IT01": ORANGE}
    for ent, grp in eur.groupby("EntityKey"):
        ax.plot(grp.Date, grp.ICBalance_LC, lw=1.2, color=colors.get(ent, GREY), label=ent)
    lim = pa.set_index("EntityKey").loc["SIG-FR01", "ICBorrowingLimit_LC"]
    ax.axhline(-lim, color=RED, ls="--", lw=1)
    ax.text(eur.Date.min(), -lim - 2.2e6, f"France borrowing limit EUR {lim / 1e6:,.0f}m", color=RED, fontsize=8)
    ax.axhline(0, color="#CCCCCC", lw=0.8)
    millions(ax)
    ax.legend(frameon=False, fontsize=8, loc="upper left", ncol=3)
    ax.set_title("EUR pool: intercompany balance by participant (negative = borrowing), EUR")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax = axes[1]
    on = st.groupby("BankKey").Status.apply(lambda s: (s == "On time").mean()).sort_index()
    bars = ax.bar(on.index, on.values * 100, color=[RED if v < 0.97 else BLUE for v in on.values])
    ax.axhline(99, color=GREY, ls="--", lw=1)
    ax.text(-0.4, 99.1, "Target 99%", fontsize=8, color=GREY)
    for b, v in zip(bars, on.values):
        ax.text(b.get_x() + b.get_width() / 2, v * 100 + 0.05, f"{v:.1%}", ha="center", fontsize=7.5)
    ax.set_ylim(94, 100.5)
    ax.set_title("Statements received by 07:00, by bank (%)")
    fig.suptitle("Cash pool and bank statements: synthetic data, chart drawn by src/module_charts.py",
                 x=0.01, ha="left", fontsize=8, color=GREY)
    fig.tight_layout()
    fig.savefig(OUT / "16_cash_pool_statements_chart.png", dpi=130)
    plt.close(fig)


def controls():
    ct = read("FactControlTest", ["QuarterEnd"])
    dc = read("DimControl")
    on = read("FactOnboarding", ["PlannedDate", "ActualDate"])
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2), gridspec_kw={"width_ratios": [1, 1.2, 1.2]})
    ax = axes[0]
    q = ct[ct.Exceptions > 0].groupby(ct.QuarterEnd.dt.strftime("%b %y"), sort=False).size()
    allq = ct.QuarterEnd.drop_duplicates().sort_values().dt.strftime("%b %y")
    q = q.reindex(allq, fill_value=0)
    ax.bar(q.index, q.values, color=[RED if i == len(q) - 1 else BLUE for i in range(len(q))])
    for i, v in enumerate(q.values):
        ax.text(i, v + 0.05, str(v), ha="center", fontsize=8)
    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
    ax.set_title("Controls with exceptions (of 12 tested)")
    ax.tick_params(axis="x", rotation=45, labelsize=7.5)
    ax = axes[1]
    last = ct[ct.QuarterEnd == ct.QuarterEnd.max()].merge(dc[["ControlID", "Area", "KeyControl"]], on="ControlID")
    last = last.sort_values("ControlID", ascending=False)
    cols = [RED if e > 0 else "#7FB77E" for e in last.Exceptions]
    ax.barh(last.ControlID + " · " + last.Area, [1] * len(last), color=cols)
    for i, (e, k) in enumerate(zip(last.Exceptions, last.KeyControl)):
        ax.text(0.02, i, ("Exception" if e > 0 else "Passed") + (" · key control" if k == "Yes" else ""),
                va="center", fontsize=7.5, color="white")
    ax.set_xticks([])
    ax.tick_params(axis="y", labelsize=7.5)
    ax.set_title(f"Control matrix, {ct.QuarterEnd.max():%d %b %Y}")
    ax = axes[2]
    on = on.sort_values(["NewEntityKey", "StepNo"], ascending=[True, False])
    lab = on.NewEntityKey.str.replace("SIG-", "") + " · " + on.Step
    late = on.DaysLate.fillna(0)
    cols = [GREY if s == "Done" else ORANGE for s in on.Status]
    ax.barh(lab, late, color=cols)
    for i, (v, s) in enumerate(zip(late, on.Status)):
        ax.text(max(v, 0) + 1, i, f"{int(v)} d late" + ("" if s == "Done" else f" · {s.lower()}"), va="center",
                fontsize=7)
    ax.tick_params(axis="y", labelsize=6.8)
    ax.set_xlim(0, 110)
    ax.set_title("New-entity onboarding: days late by step")
    fig.suptitle("Bank access and controls: synthetic data, chart drawn by src/module_charts.py",
                 x=0.01, ha="left", fontsize=8, color=GREY)
    fig.tight_layout()
    fig.savefig(OUT / "17_controls_onboarding_chart.png", dpi=130)
    plt.close(fig)


def liquidity_stress():
    t = read("FactStressTest", ["QuarterEnd"]).merge(read("DimStressScenario"), on="ScenarioKey")
    path = read("FactStressPath", ["QuarterEnd"])
    cp = read("FactCounterpartyExposure", ["QuarterEnd"]).merge(read("DimBank")[["BankKey", "BankLabel"]], on="BankKey")
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.4), gridspec_kw={"width_ratios": [1.25, 1.1, 1.1]})

    ax = axes[0]
    h = t.pivot_table(index="ScenarioSort", columns="QuarterEnd", values="Headroom_CHF") / 1e6
    names = t.drop_duplicates("ScenarioSort").set_index("ScenarioSort")["ScenarioName"]
    lim = max(abs(h.values.min()), abs(h.values.max()))
    ax.imshow(h.values, cmap="RdYlGn", vmin=-lim, vmax=lim, aspect="auto")
    for i in range(h.shape[0]):
        for j in range(h.shape[1]):
            ax.text(j, i, f"{h.values[i, j]:+.0f}", ha="center", va="center", fontsize=7.5)
    ax.set_yticks(range(len(h)), names[h.index])
    ax.set_xticks(range(h.shape[1]), [d.strftime("%b %y") for d in h.columns], rotation=45, fontsize=7.5)
    ax.set_title("Low point minus reserve, CHF m (13 weeks)")
    for sp in ax.spines.values():
        sp.set_visible(False)

    ax = axes[1]
    q = path.QuarterEnd.max()
    last = path[path.QuarterEnd == q]
    first = t[t.QuarterEnd == q].set_index("ScenarioKey")
    cols = {"S0": NAVY, "S1": ORANGE, "S2": RED, "S3": BLUE, "S4": "#6C3483"}
    for k, g in last.groupby("ScenarioKey"):
        y = [first.loc[k, "OpeningLiquidity_CHF"]] + list(g.sort_values("Week").Liquidity_CHF)
        ax.plot(range(0, len(y)), y, color=cols[k], lw=1.6, label=first.loc[k, "ScenarioName"])
    ax.axhline(last.Reserve_CHF.iloc[0], color=GREY, ls="--", lw=1)
    ax.text(13, last.Reserve_CHF.iloc[0], " reserve", va="center", fontsize=7.5, color=GREY)
    millions(ax)
    ax.set_xlabel("Week")
    ax.legend(fontsize=7, frameon=False, ncol=3, loc="lower left")
    ax.set_title(f"Liquidity path from {q:%d %b %Y}")

    ax = axes[2]
    qb = cp[cp.Status == "Over limit only after look-through"].QuarterEnd.min()
    x = cp[cp.QuarterEnd == qb].sort_values("Limit_CHF", ascending=False)
    lab = x.BankLabel.str.replace("Regional Bank ", "Reg. ")
    ax.bar(lab, x.Direct_CHF / x.Limit_CHF, color=BLUE, label="Accounts and deposits")
    ax.bar(lab, x.PositiveMTM_CHF / x.Limit_CHF, bottom=x.Direct_CHF / x.Limit_CHF, color=GREY, label="FX hedge MTM")
    ax.bar(lab, x.LookThrough_CHF / x.Limit_CHF, bottom=(x.Direct_CHF + x.PositiveMTM_CHF) / x.Limit_CHF,
           color=ORANGE, label="Fund look-through")
    ax.axhline(1, color=RED, ls="--", lw=1)
    for i, u in enumerate(x.TotalUtilisation):
        ax.text(i, u + 0.02, f"{u:.0%}", ha="center", fontsize=7.5, color=RED if u > 1 else "black")
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
    ax.tick_params(axis="x", rotation=45, labelsize=7.5)
    ax.set_ylim(0, 1.25)
    ax.legend(fontsize=7, frameon=False, loc="upper left", ncol=3, bbox_to_anchor=(0, 1.02))
    ax.set_title(f"Bank limit use with look-through, {qb:%b %Y}")
    fig.suptitle("Liquidity stress test: synthetic data, chart drawn by src/module_charts.py",
                 x=0.01, ha="left", fontsize=8, color=GREY)
    fig.tight_layout()
    fig.savefig(OUT / "18_liquidity_stress_chart.png", dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    facility()
    cash_pool()
    controls()
    liquidity_stress()
    print("charts written to", OUT)
