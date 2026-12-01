# BME 462L · Wearable EEG seizure-monitoring prototype

**Big Little Dogs** · Aarushi Singh, Maya Singla, Nitin Nagarajan, and Brandon Aghnatios · Duke University

This is the reproducibility package for our final design review. The cap records one EEG channel, motion, optical pulse, temperature, and humidity to microSD. A separate EEG detector flags possible absence-like patterns for review. The package includes our original bench and SD recordings, the scored survey inputs with identifying fields removed, the figure and replay code, and the two Arduino sketches.

[Final design review](https://docs.google.com/presentation/d/1Iu0SnxqbFJT7Yen_k4sNJEWMQi6CvuvIVGbJdWs4TYk/edit) · [Prototype handoff guide](docs/prototype-handoff.pdf) · [Figure-to-data index](docs/figures.md)

## Reproduce the figures

Install **Git** and **Python 3.11 or newer**. Use Terminal on macOS or PowerShell on Windows. In VS Code, open the cloned folder and use **Terminal → New Terminal**.

**macOS / Linux**

```sh
cd "$HOME/Desktop"
git clone https://github.com/baghnatios/seizuredetection.git
cd seizuredetection
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python reproduce.py
```

**Windows PowerShell**

```powershell
Set-Location ([Environment]::GetFolderPath('Desktop'))
git clone https://github.com/baghnatios/seizuredetection.git
Set-Location seizuredetection
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe reproduce.py
```

Open **`build/figures/`** for the PNGs. The run also creates `build/project_measurements.json`, `build/verification/bench.csv`, and a fresh `build/prototype-handoff.pdf`. The default command runs locally without clinical data or FFmpeg.

![Synchronized EEG and infrared pulse from the prototype microSD card](docs/sd-eeg-and-pulse.png)

### Replays and clinical figures

- **MP4 animations.** Install [FFmpeg](https://ffmpeg.org/download.html), make sure it is on PATH, then run the same command with `--videos`. It generates the scripted and on-cap control MP4s.
- **Temple waveform figures.** Obtain TUSZ **v2.0.6** directly from [Temple NEDC](https://isip.piconepress.com/projects/nedc/html/tuh_eeg/). The [access agreement](https://isip.piconepress.com/projects/nedc/forms/tuh_eeg.pdf) prohibits redistributing the corpus. With approved data on your computer, run `.venv/bin/python reproduce.py --tusz-dir "/path/to/tusz_v2.0.6"` (Windows uses the Python path above). This adds the clinical waveform, blink-versus-seizure FFT/autocorrelation plot and the browser replay. Add `--videos` for the clinical MP4. These examples need only the cohort’s selected EDF, `aaaaafcf_s009_t009.edf`.
- **Full clinical evaluation.** Run `.venv/bin/python analysis/detector/montage_study/study.py --tusz-dir "/path/to/tusz_v2.0.6" --nested --output build/tusz-study` with the cohort listed in `analysis/detector/holdout/cohort.json`. This refits the models and replays the 31-record cohort. This is a separate, slower run and needs a new output directory.
- **Łątka recordings.** The repository contains cohort-level results and replay code. With separately authorized EDFs, supply `--latka-dir "/path/to/latka"` to `analysis/detector/montage_study/verify.py`, with `--study-summary data/aggregates/frozen_model.json --output build/latka-check`. The raw recordings are excluded.

The cohort charts available on a fresh clone use saved aggregate statistics. The scripts above recompute those statistics with authorized recordings. The appendix shows the exact inputs and provenance for each figure.

## Read a saved SD recording

To open the same browser viewer used in the review:

```sh
.venv/bin/python viewer/sd_viewer.py --data-dir data/cap
```

On Windows, replace `.venv/bin/python` with `.\.venv\Scripts\python.exe`. Select **Session 0007**. Use **25:21–25:29** for the six-channel excerpt shown in the presentation or click **Full recording**. The browser opens a local address and the CSV data stay on your computer.

For a new recording, put the matching `EEG####.CSV` and `SEN####.CSV` files in one folder and point `--data-dir` there. The [handoff guide](docs/prototype-handoff.pdf) gives the startup, safe stop, and card-removal steps. Firmware-specific setup is in the [continuous recorder](firmware/continuous/Sensors_With_EEG_RP2040_SD/README.md) and [EEG event logger](firmware/event/BME462_Event_Logger/README.md) READMEs.

## How the results were produced

- **Physical cap and SD logging.** Session 0007 recorded 45 min 28 s, 22.82 MB, and 682,109 consecutive EEG samples. The continuous sketch that recorded those files is included. EEG and sensor streams are aligned by their shared microsecond timestamps.
- **Frozen detector.** The model scores 1.5-second EEG windows every 125 ms. A quadratic logistic model uses waveform shape, rhythmic repetition, and spectral features. Three consecutive scores at or above 0.85 raise a possible-event flag. The scripted signal produced two alerts, each 1.375 seconds after onset. Two separate cap controls produced zero alerts.
- **Clinical replays.** Participant-held-out Temple folds matched 92/120 labeled events across the forehead and 83/120 from forehead to temple. On the independent Łątka recordings, the fixed forehead-to-temple model matched 10/12 point markers within ±5 s. The marker match rate has limited meaning without complete reference intervals.
- **Wear trial.** All 16 respondents reported fit and contact. The group WEAR mean was 4.66/6. Five of six comfort dimensions met the revised cutoff, so the overall comfort criterion was missed. Setup was assisted.
- **Evidence limits.** Continuous recording was demonstrated on hardware. The separate EEG-triggered alert and event save were checked in replay and software simulation. A complete physical EEG-to-LED-to-card test remains open. The power figure uses engineering estimates. This is a course prototype.

## Repository map

| Path | Contents |
| --- | --- |
| `reproduce.py` | Single entry point for the review figures and verification output |
| `analysis/figures/` | Individual figure, video, and handoff-document generators |
| `analysis/detector/` | Synthetic signal generator, EEG features, replay, training, and evaluation |
| `data/` | Minimal source recordings, anonymized scoring inputs, model parameters, and aggregate results |
| `firmware/` | Continuous recorder and EEG event recorder for the Feather RP2040 Adalogger |
| `viewer/` | Local SD card viewer |
| `docs/` | Reproduction index and printable handoff guide |
