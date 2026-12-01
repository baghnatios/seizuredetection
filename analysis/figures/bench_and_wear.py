"""Build the SD, environmental, and anonymized wear-trial figures."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = ROOT / "build" / "figures"
PAPER, INK = "#f4ede3", "#453a33"
BLUE, RUST, GREEN = "#225a80", "#9a4825", "#277365"
plt.rcParams.update({
    "axes.facecolor": PAPER, "figure.facecolor": PAPER, "savefig.facecolor": PAPER,
    "axes.spines.top": False, "axes.spines.right": False, "font.size": 12,
    "text.color": INK, "axes.labelcolor": INK, "xtick.color": INK, "ytick.color": INK,
})


def save(fig, name):
    fig.savefig(OUT / f"{name}.png", dpi=170)
    plt.close(fig)


def plotted(axis, time, values, label, color):
    axis.plot(time, values, color=color, lw=1.7)
    axis.set_ylabel(label)
    axis.grid(axis="y", alpha=.22)
    axis.set_axisbelow(True)


def cap():
    """Align the SD files to the earlier first timestamp without resampling EEG."""
    eeg = pd.read_csv(DATA / "cap/EEG0007.CSV")
    sensors = pd.read_csv(DATA / "cap/SEN0007.CSV")
    origin = min(eeg.time_us.iloc[0], sensors.time_us.iloc[0])
    te = (eeg.time_us - origin) / 1e6
    ts = (sensors.time_us - origin) / 1e6
    # These endpoints reproduce the displayed 2.2-second blink/pulse excerpt.
    start, stop = 2558.8, 2561.0
    e = te.between(start, stop)
    s = ts.between(start, stop) & sensors.contact.eq(1)
    fig, (upper, lower) = plt.subplots(2, 1, sharex=True, figsize=(8.6, 5.072))
    plotted(upper, te[e] - start, eeg.eeg_raw[e], "EEG\nADC counts", BLUE)
    plotted(lower, ts[s] - start, sensors.ir_ac[s], "Infrared PPG\nAC counts", RUST)
    # The dashed marks are matching annotations from the team’s demo, not model alerts.
    for blink in [2559.331, 2559.867, 2560.511]:
        upper.axvline(blink - start, color="#705950", lw=1, ls="--", alpha=.65)
    upper.set(ylim=(520, 2470), yticks=[750, 1500, 2250])
    lower.set(yticks=[-1000, 0, 1000], xlim=(0, stop - start),
              xticks=[0, .5, 1, 1.5, 2], xlabel="Seconds from 42:38.80 in the SD log")
    fig.align_ylabels()
    fig.subplots_adjust(left=.17, right=.97, top=.96, bottom=.14, hspace=.13)
    save(fig, "sd-eeg-and-pulse")

    motion = ts.between(1446, 1453) & sensors.movement_valid.eq(1)
    fig, axis = plt.subplots(figsize=(7, 3.25), layout="constrained")
    plotted(axis, ts[motion] - 1446, sensors.movement_rms_g[motion], "Movement RMS (g)", GREEN)
    axis.set(xlabel="Seconds from 24:06 in the SD log", title="Motion sensor response")
    save(fig, "sd-motion")

    # The firmware repeats slow sensor readings between updates. Preserve that
    # timing and leave missing or unstable pulse values as gaps in the figure.
    channels = [
        (te, eeg.eeg_raw, "EEG (ADC counts)", BLUE),
        (ts, sensors.ir_ac.where(sensors.contact.eq(1) & sensors.ppg_fresh.eq(1)), "Optical pulse (IR AC)", RUST),
        (ts, sensors.hr_bpm.where(sensors.hr_stable.eq(1) & sensors.hr_available.eq(1)
                                  & sensors.contact.eq(1) & sensors.ppg_fresh.eq(1)), "Stable heart rate (bpm)", "#984262"),
        (ts, sensors.movement_rms_g.where(sensors.movement_valid.eq(1)), "Head motion (g RMS)", GREEN),
        (ts, sensors.temp_f.where(sensors.environment_valid.eq(1)), "Temperature (°F)", RUST),
        (ts, sensors.humidity_pct.where(sensors.environment_valid.eq(1)), "Humidity (% RH)", BLUE),
    ]
    fig, panels = plt.subplots(3, 2, sharex=True, figsize=(11, 7), layout="constrained")
    for axis, (time, values, label, color) in zip(panels.flat, channels):
        window = time.between(1521, 1529)
        plotted(axis, time[window] - 1521, values[window].replace([np.inf, -np.inf], np.nan), label, color)
    for axis in panels[-1]:
        axis.set_xlabel("Seconds from 25:21 in the SD log")
    fig.suptitle("Session 0007 · Synchronized sensor channels")
    save(fig, "sd-viewer-excerpt")

    # Duration and bytes describe the full SD session, not the plotted excerpts.
    paths = [DATA / "cap" / name for name in ("EEG0007.CSV", "SEN0007.CSV")]
    assert eeg.sample_index.diff().dropna().eq(1).all()
    assert eeg.acquisition_drop_events.eq(0).all() and eeg.log_queue_drops.eq(0).all()
    report = {"duration_s": max(te.iloc[-1], ts.iloc[-1]), "bytes": sum(p.stat().st_size for p in paths),
              "eeg_samples": len(eeg), "sensor_rows": len(sensors), "motion_excerpt_max_g": float(sensors.movement_rms_g[motion].max())}
    return report


def environmental():
    """Convert the AHT20 integer serial fields into Celsius and percent RH."""
    data = pd.read_csv(DATA / "bench/aht20.csv").query("valid == 1")
    t = data.t_us / 1e6
    temp, rh = data.temp_centi_C / 100, data.humidity_centi_percent / 100
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(9, 4.65), layout="constrained")
    for ax, values, color, label, ticks in zip(
        axes, (temp, rh), (RUST, BLUE), ("Temperature (°C)", "Relative humidity (%)"),
        ([22, 24, 26, 28], [45, 55, 65, 75, 85]),
    ):
        plotted(ax, t, values, label, color)
        ax.set(yticks=ticks, xlim=(0, 120))
    axes[1].set_xlabel("Elapsed time (s)")
    save(fig, "aht20-hand-and-breath")
    return {"valid_samples": len(data), "temperature_c_start_peak_end": [temp.iloc[0], temp.max(), temp.iloc[-1]],
            "relative_humidity_start_peak_end": [rh.iloc[0], rh.max(), rh.iloc[-1]]}


def wear_trial():
    """Score the original 16 surveys with only the retained numeric responses."""
    data = pd.read_csv(DATA / "wear/anonymous_responses.csv")
    items = data[[f"wear_{i}" for i in range(1, 15)]].copy()
    # Items phrased negatively use the opposite 1–6 scale. Reverse them before
    # averaging each wearer’s 14 answers and calculating the group statistics.
    reverse = [f"wear_{i}" for i in (9, 10, 11, 12, 14)]
    items[reverse] = 7 - items[reverse]
    scores = items.mean(axis=1)
    ci = stats.t.interval(.95, len(scores)-1, loc=scores.mean(), scale=stats.sem(scores))
    names = ["Emotion", "Attachment", "Harm", "Perceived change", "Movement", "Anxiety"]
    crs = data[[name.lower().replace(" ", "_") for name in names]]
    # Comfort is scored separately in each dimension. A good group average
    # across dimensions would conceal a miss of the all-six cutoff.
    means, deviations = crs.mean(), crs.std()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), layout="constrained")
    axis = axes[0]
    axis.plot(np.arange(1, len(scores)+1), sorted(scores), "o", color=GREEN)
    axis.axhline(4, ls="--", color=RUST)
    axis.set(xlabel="Wearers, sorted by WEAR score", ylabel="WEAR (out of 6)", ylim=(0, 6.2),
             title=f"Social acceptance · mean {scores.mean():.2f}/6")
    axis = axes[1]
    axis.barh(names, means, xerr=deviations, color=[BLUE if value < 4 else RUST for value in means],
              alpha=.87, capsize=3)
    axis.axvline(4, ls="--", color=RUST)
    axis.invert_yaxis()
    axis.set(xlabel="Comfort rating (0–10, higher = more discomfort)", xlim=(0, 10),
             title="Comfort · mean ± sample SD")
    save(fig, "wear-and-comfort")
    return {"participants": len(data), "fit_yes": int(data.reported_fit.sum()),
            "contact_yes": int(data.reported_contact.sum()),
            "head_range_in": [float(data.head_circumference_in.min()), float(data.head_circumference_in.max())],
            "wear_mean": float(scores.mean()), "wear_sd": float(scores.std()), "wear_ci_95": list(ci),
            "wear_at_least_4": int(scores.ge(4).sum()),
            "crs_mean": dict(zip(names, means)), "crs_sd": dict(zip(names, deviations)),
            "crs_below_revised_cutoff": int(means.lt(4).sum())}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"sd": cap(), "aht20": environmental(), "wear_trial": wear_trial()}
    (OUT.parent / "project_measurements.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
