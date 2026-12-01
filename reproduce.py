"""Generate the design-review figures and verification outputs from the checkout."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
FIGURES = ROOT / "analysis" / "figures"
MODEL = ROOT / "analysis" / "detector" / "montage_study"
FROZEN = ROOT / "data" / "aggregates" / "frozen_model.json"
BUILD = ROOT / "build"


def run(script, *args, env=None):
    print(f"Running {script.name}", flush=True)
    subprocess.run([sys.executable, str(script), *map(str, args)], cwd=ROOT, check=True, env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--videos", action="store_true", help="Also render replay MP4s with FFmpeg")
    parser.add_argument("--tusz-dir", type=Path, help="Approved TUSZ v2.0.6 folder or single-example folder")
    args = parser.parse_args()
    if args.videos and shutil.which("ffmpeg") is None:
        parser.error("--videos requires ffmpeg on PATH")
    temple = args.tusz_dir.expanduser().resolve() if args.tusz_dir else None
    if temple and not next(temple.rglob("aaaaafcf_s009_t009.edf"), None):
        parser.error("The Temple example aaaaafcf_s009_t009.edf was not found under --tusz-dir")

    # These plots depend only on committed inputs, so a teacher can run the
    # default build without a clinical account or a video encoder.
    for name in ["bench_and_wear", "review_summary", "model_examples", "handoff"]:
        run(FIGURES / f"{name}.py")
    video_flags = ["--videos"] if args.videos else []
    for name in ["generated_replay", "cap_replay"]:
        run(FIGURES / f"{name}.py", *video_flags)

    # Each verifier requires a new directory. Stage and swap it so an interrupted
    # run does not overwrite the last successfully generated verification output.
    with TemporaryDirectory(dir=BUILD) as temp:
        target = Path(temp) / "verification"
        run(MODEL / "verify.py", "--study-summary", FROZEN, "--output", target)
        saved = BUILD / "verification"
        saved.mkdir(exist_ok=True)
        for item in target.iterdir():
            item.replace(saved / item.name)

    if temple:
        env = dict(os.environ, TUSZ_DIR=str(temple))
        run(FIGURES / "blink_vs_absence.py", env=env)
        run(FIGURES / "temple_replay.py", *video_flags, env=env)
        run(MODEL / "build_replay.py", "--tusz-dir", temple, "--output", BUILD / "clinical-replay.html")
    else:
        print("Clinical aggregate figures generated. Raw Temple plots require --tusz-dir.")
    print(f"Figures: {BUILD / 'figures'}")


if __name__ == "__main__":
    main()
