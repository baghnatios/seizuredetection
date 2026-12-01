"""Visualize the saved aggregate clinical results and design review estimates."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "aggregates"
OUT = ROOT / "build" / "figures"
BLUE, RUST, GREEN = "#225a80", "#9a4825", "#277365"
plt.rcParams.update({
    "figure.facecolor": "#f4ede3", "axes.facecolor": "#f4ede3",
    "axes.spines.top": False, "axes.spines.right": False,
})


def save(fig, filename):
    fig.savefig(OUT / filename, dpi=170)
    plt.close(fig)


def clinical():
    results = json.loads((DATA / "clinical_results.json").read_text())
    result_sets = [
        (results["temple"]["nested_by_pair"], "Temple · held-out participant folds", "hits", "events"),
        (results["latka"]["by_pair"], "Łątka · timestamp matches within ±5 s", "matches", "markers"),
    ]
    fig, panels = plt.subplots(1, 2, figsize=(10, 3.5), layout="constrained")
    labels = ["Across forehead", "Forehead to temple"]
    for axis, (rows, title, numerator, denominator) in zip(panels, result_sets):
        fractions = [row[numerator] / row[denominator] for row in rows]
        bars = axis.barh(labels, fractions, color=[BLUE, GREEN])
        axis.bar_label(bars, [f'{r[numerator]}/{r[denominator]}' for r in rows], padding=4)
        axis.invert_yaxis()
        axis.set(xlim=(0, 1.1), xlabel="Fraction of labeled events or markers", title=title)
        axis.set_xticks(np.arange(0, 1.01, .25), labels=["0%", "25%", "50%", "75%", "100%"])
    save(fig, "clinical-aggregate-results.png")


def estimates():
    review = json.loads((DATA / "review_estimates.json").read_text())
    cost, power = review["cost"], review["power"]
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 3.8), layout="constrained")
    points = [cost["current_usa_recurring_usd"], cost["current_uganda_landed_usd"]]
    ranges = [cost["projected_usa_usd"], cost["projected_uganda_usd"]]
    y = [0, 1]
    axes[0].scatter(points, y, c=RUST, zorder=2, label="Current estimate")
    axes[0].hlines(y, [a for a, _ in ranges], [b for _, b in ranges], color=BLUE, lw=6, label="Redesign range")
    axes[0].axvline(cost["target_usd"], c=GREEN, ls="--", label="Target")
    axes[0].set(yticks=y, yticklabels=["US recurring", "Uganda landed"],
                ylim=(-.45, 1.45), xlim=(0, 180), xlabel="Estimated USD per unit", title="Cost estimates")
    axes[0].legend(fontsize=8, loc="lower center", bbox_to_anchor=(.5, -.36), ncol=2)
    low, high = power["alkaline"]["estimated_hours"]
    axes[1].hlines(0, low, high, color=RUST, lw=7)
    axes[1].scatter(power["redesign"]["estimated_hours"], 1, color=BLUE)
    axes[1].axvline(power["target_hours"], c=GREEN, ls="--")
    axes[1].set(yticks=y, yticklabels=["9 V prototype", "LiPo redesign"], xlim=(0, 40),
                ylim=(-.45, 1.45), xlabel="Estimated hours", title="Runtime estimates")
    save(fig, "cost-and-power-estimates.png")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    clinical()
    estimates()
