#!/usr/bin/env python3
"""Browse paired BME 462 microSD recordings on this computer."""
import argparse
from array import array
from bisect import bisect_left, bisect_right
import csv
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit
import webbrowser


# Each channel is read only when its firmware quality flags permit it.
EEG_CHANNELS = {"eeg": ("eeg_raw", ())}
SENSOR_CHANNELS = {
    "ppg": ("ir_ac", ("ppg_fresh", "contact")),
    "hr": ("hr_bpm", ("ppg_fresh", "contact", "hr_available", "hr_stable")),
    "motion": ("movement_rms_g", ("movement_valid",)),
    "temp": ("temp_f", ("environment_valid",)),
    "humidity": ("humidity_pct", ("environment_valid",)),
}


def find_sessions(folder):
    files = {}
    for path in sorted(folder.iterdir()):
        match = re.fullmatch(r"(EEG|SEN)([0-9]+)\.csv", path.name, re.IGNORECASE)
        if match and path.is_file():
            kind, number = match.groups()
            files.setdefault(number, {}).setdefault(kind.upper(), path)
    return {
        number: (pair["EEG"], pair["SEN"])
        for number, pair in files.items()
        if {"EEG", "SEN"} <= pair.keys()
    }


def read_log(path, channels):
    times = array("q")
    values = {name: array("d") for name in channels}
    required = {"time_us"}
    for column, flags in channels.values():
        required.update((column, *flags))
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        missing = required.difference(rows.fieldnames or ())
        if missing:
            raise ValueError(f"{path.name} is missing {', '.join(sorted(missing))}.")
        for row in rows:
            try:
                stamp = int(row["time_us"])
                readings = [
                    float(row[column] or "nan")
                    if all(row[flag] == "1" for flag in flags) else math.nan
                    for column, flags in channels.values()
                ]
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path.name}, line {rows.line_num}: invalid sensor data.") from exc
            if times and stamp <= times[-1]:
                raise ValueError(f"{path.name}, line {rows.line_num}: timestamps must increase.")
            times.append(stamp)
            for series, value in zip(values.values(), readings):
                series.append(value)
    if not times:
        raise ValueError(f"{path.name} has no readings.")
    return times, values


def window_points(times, values, origin, start, end, pixel_width):
    """Keep local extrema in overview plots and leave gaps where values are unavailable."""
    first = bisect_left(times, origin + start * 1e6)
    stop = bisect_right(times, origin + end * 1e6)
    block = max(1, math.ceil((stop - first) / pixel_width))
    points = []
    low = high = None
    count = 0

    def flush():
        if low is not None:
            for index in sorted({low, high}):
                points.append([(times[index] - origin) / 1e6, values[index]])

    for i in range(first, stop):
        value = values[i]
        if not math.isfinite(value):
            flush()
            if points and points[-1][1] is not None:
                points.append([(times[i] - origin) / 1e6, None])
            low = high = None
            count = 0
            continue
        if low is None:
            low = high = i
        else:
            if value < values[low]:
                low = i
            if value > values[high]:
                high = i
        count += 1
        if count == block:
            flush()
            low = high = None
            count = 0
    flush()
    return points


class Recording:
    def __init__(self, paths):
        self.paths = paths
        self.eeg_time, self.eeg = read_log(paths[0], EEG_CHANNELS)
        self.sensor_time, self.sensors = read_log(paths[1], SENSOR_CHANNELS)
        self.origin = min(self.eeg_time[0], self.sensor_time[0])
        self.duration = (max(self.eeg_time[-1], self.sensor_time[-1]) - self.origin) / 1e6

    def metadata(self):
        return {
            "duration": self.duration,
            "files": [path.name for path in self.paths],
            "bytes": sum(path.stat().st_size for path in self.paths),
        }

    def traces(self, start, end):
        result = {}
        for times, channels in ((self.eeg_time, self.eeg), (self.sensor_time, self.sensors)):
            for name, values in channels.items():
                result[name] = window_points(times, values, self.origin, start, end, 900)
        return result


PAGE = r"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SD Card Viewer</title>
<style>
:root{color:#172332;background:#fff;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
*{box-sizing:border-box}body{margin:0}main{max-width:1320px;margin:auto;padding:34px 34px 24px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:18px;flex-wrap:wrap}
h1{font-size:36px;letter-spacing:-.035em;line-height:1.1;margin:0 0 9px}
#source,#status,.units{color:#506173}#source,#status{margin:0}
.controls{margin:22px 0 16px;display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px}
label{display:grid;gap:4px;color:#3c4e60;font-size:13px;font-weight:600}
input,select,button{font:inherit;color:inherit;background:#fff;border:1px solid #cbd5df;border-radius:7px;height:39px;padding:0 11px}
input{width:90px}button{cursor:pointer;font-weight:600}
button.primary{background:#183f61;color:white;border-color:#183f61}
button:hover{border-color:#183f61}
:focus-visible{outline:2px solid #437aa5;outline-offset:2px}
#status{font-variant-numeric:tabular-nums;font-size:13px;min-height:19px}
#status.error{color:#a02626}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:12px}
.chart{border:1px solid #e0e7ed;border-radius:11px;padding:11px 12px 8px;min-width:0}
.chart h2{font-size:15px;margin:0 0 3px;display:flex;align-items:baseline;gap:8px}
.units{font-weight:400;font-size:12px}
canvas{display:block;width:100%;height:154px}
footer{color:#506173;font-size:12px;margin-top:11px}
@media(max-width:700px){main{padding:23px 16px}.grid{grid-template-columns:1fr}}
</style>
<main>
<header><div><h1>SD Card Viewer</h1><p id="source">Loading microSD recording…</p></div></header>
<form id="range" class="controls">
<label>Recording<select id="session"></select></label>
<label>Start<input id="start" inputmode="decimal" value="00:00" aria-label="Start in minutes and seconds"></label>
<label>End<input id="end" inputmode="decimal" value="00:00" aria-label="End in minutes and seconds"></label>
<button class="primary">Plot range</button><button id="full" type="button">Full recording</button>
</form>
<p id="status" role="status" aria-live="polite"></p>
<div id="grid" class="grid"></div>
<footer>All plots share elapsed time. Heart rate is shown only when the device marks it stable.</footer>
</main>
<script>
const metrics = [
  ["eeg","EEG","ADC counts","#245c85"], ["ppg","Optical pulse","infrared AC counts","#ae5a23"],
  ["hr","Stable heart rate","bpm","#984262"], ["motion","Head motion","g RMS","#277365"],
  ["temp","Temperature","°F","#9c522d"], ["humidity","Humidity","% RH","#3e688b"]
];
const byId = id => document.getElementById(id);
const select = byId("session"), startField = byId("start"), endField = byId("end");
const views = {};
let duration = 0, start = 0, end = 0, series = {}, requestNumber = 0;
for (const [key, name, unit, color] of metrics) {
  const panel = document.createElement("section");
  panel.className = "chart";
  panel.innerHTML = "<h2></h2><canvas role='img'></canvas>";
  const title = panel.querySelector("h2"), unitLabel = document.createElement("span");
  title.textContent = name;
  unitLabel.textContent = unit;
  unitLabel.className = "units";
  title.append(unitLabel);
  const canvas = panel.querySelector("canvas");
  canvas.setAttribute("aria-label", name + " over elapsed time in " + unit);
  byId("grid").append(panel);
  views[key] = {canvas, color};
}

function stamp(seconds, precision = 0) {
  const rounded = Number(seconds.toFixed(precision));
  const minutes = Math.floor(rounded / 60);
  const remainder = (rounded - 60 * minutes).toFixed(precision);
  return String(minutes).padStart(2, "0") + ":" + remainder.padStart(precision ? 3 + precision : 2, "0");
}

function parseTime(value) {
  const input = value.trim();
  if (/^\d+(\.\d+)?$/.test(input)) return Number(input);
  if (/^\d+:[0-5]?\d(\.\d+)?$/.test(input)) {
    const [minutes, seconds] = input.split(":").map(Number);
    return minutes * 60 + seconds;
  }
  return NaN;
}

function status(message, isError = false) {
  byId("status").textContent = message;
  byId("status").classList.toggle("error", isError);
}

async function api(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not read the recording.");
  return data;
}

function draw() {
  if (!Object.keys(series).length) return;
  for (const [key, {canvas, color}] of Object.entries(views)) {
    const context = canvas.getContext("2d"), w = canvas.clientWidth, h = canvas.clientHeight;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    context.scale(scale, scale);
    const left = 57, right = w - 18, top = 11, bottom = h - 26;
    const data = series[key], finite = data.filter(point => point[1] !== null);
    let low = finite.reduce((v,p) => Math.min(v,p[1]), Infinity);
    let high = finite.reduce((v,p) => Math.max(v,p[1]), -Infinity);
    const minimumPadding = {motion:.002,temp:.025,humidity:.025,hr:1,eeg:2,ppg:20}[key];
    const pad = Math.max((high-low)*.09, minimumPadding);
    low -= pad;
    high += pad;
    const x = time => left + (time - start) / (end - start) * (right - left);
    const y = value => bottom - (value - low) / (high - low) * (bottom - top);
    context.font = "11px -apple-system, sans-serif";
    context.fillStyle = "#506173";
    context.strokeStyle = "#e5ebf0";
    context.lineWidth = 1;
    for (let i=0; i<=4; i++) {
      const time = start + (end-start) * i / 4;
      const xx = x(time);
      context.beginPath(); context.moveTo(xx,top); context.lineTo(xx,bottom); context.stroke();
      context.textAlign = "center";
      context.fillText(stamp(time, end-start < 60 ? 1 : 0),xx,h-8);
    }
    if (!finite.length) {
      context.fillText("No valid readings in this range",(left+right)/2,(top+bottom)/2);
      continue;
    }
    context.textAlign = "right";
    const formatNumber = new Intl.NumberFormat("en-US", {
      maximumFractionDigits: ["motion"].includes(key) ? 3 : ["temp","humidity","hr"].includes(key) ? 2 : 0
    });
    for (let i=0; i<=3; i++) {
      const value = low + (high-low)*i/3;
      const yy = y(value);
      context.beginPath(); context.moveTo(left,yy); context.lineTo(right,yy); context.stroke();
      context.fillText(formatNumber.format(value),left-6,yy+4);
    }
    context.strokeStyle = color;
    context.fillStyle = color;
    context.lineWidth = 1.5;
    context.beginPath();
    let drawing = false;
    for (const [time,value] of data) {
      if (value === null) { drawing = false; continue; }
      if (drawing) context.lineTo(x(time),y(value));
      else context.moveTo(x(time),y(value));
      drawing = true;
    }
    context.stroke();
    if (finite.length === 1) {
      context.beginPath();
      context.arc(x(finite[0][0]),y(finite[0][1]),3,0,2*Math.PI);
      context.fill();
    }
  }
}

async function plot(begin, finish) {
  if (!Number.isFinite(begin) || !Number.isFinite(finish) || begin < 0 || finish <= begin ||
      finish > Math.ceil(duration * 1000) / 1000) {
    status("Enter an increasing range inside the recording, using minutes:seconds.", true);
    return;
  }
  const request = ++requestNumber;
  status("Reading the selected range…");
  try {
    const data = await api("/traces?" + new URLSearchParams({session:select.value,start:begin,end:finish}));
    if (request !== requestNumber) return;
    start = begin; end = finish; series = data; draw();
    status(stamp(start, 2) + "–" + stamp(end, 2) + " elapsed");
  } catch (error) {
    if (request === requestNumber) status(error.message, true);
  }
}

function full() {
  startField.value = "00:00";
  endField.value = stamp(Math.ceil(duration * 1000) / 1000, 3);
  return plot(0, parseTime(endField.value));
}

async function pick() {
  const request = ++requestNumber;
  status("Loading SD card files…");
  try {
    const info = await api("/recording?" + new URLSearchParams({session:select.value}));
    if (request !== requestNumber) return;
    duration = info.duration;
    byId("source").textContent = info.files.join(" + ") + "  ·  " + stamp(duration) + " recorded  ·  " +
      (info.bytes/1e6).toFixed(2) + " MB";
    await full();
  } catch (error) {
    if (request === requestNumber) status(error.message, true);
  }
}
byId("range").addEventListener("submit", event => {
  event.preventDefault(); plot(parseTime(startField.value), parseTime(endField.value));
});
byId("full").addEventListener("click", full);
select.addEventListener("change", pick);
window.addEventListener("resize", draw);
api("/sessions").then(sessions => {
  for (const name of sessions) select.add(new Option("Session " + name,name));
  select.value = sessions.at(-1);
  return pick();
}).catch(error => status(error.message,true));
</script>
</html>
"""


def make_handler(sessions):
    loaded_session = None
    recording = None

    class ViewerHandler(BaseHTTPRequestHandler):
        def send_document(self, payload, mime_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def send_json(self, value, status=200):
            encoded = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            self.send_document(encoded, "application/json", status)

        def do_GET(self):
            nonlocal loaded_session, recording
            url = urlsplit(self.path)
            if url.path == "/":
                self.send_document(PAGE.encode(), "text/html; charset=utf-8")
                return
            if url.path == "/sessions":
                self.send_json(sorted(sessions, key=int))
                return
            if url.path not in ("/recording", "/traces"):
                self.send_json({"error": "Page not found."}, 404)
                return
            query = parse_qs(url.query)
            session = query.get("session", [""])[0]
            if session not in sessions:
                self.send_json({"error": "Select a recording."}, 400)
                return
            try:
                if loaded_session != session:
                    recording = Recording(sessions[session])
                    loaded_session = session
                if url.path == "/recording":
                    self.send_json(recording.metadata())
                    return
                start = float(query.get("start", ["0"])[0])
                end = float(query.get("end", [str(recording.duration)])[0])
                if not 0 <= start < end <= recording.duration + .001:
                    raise ValueError("Choose a time range inside the recording.")
                self.send_json(recording.traces(start, end))
            except (ValueError, OSError) as exc:
                self.send_json({"error": str(exc)}, 400)

        def log_message(self, format, *args):
            pass

    return ViewerHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "data",
                        help="folder containing paired EEG####.CSV and SEN####.CSV files")
    parser.add_argument("--no-browser", action="store_true", help="print the link without opening a browser")
    args = parser.parse_args()
    try:
        sessions = find_sessions(args.data_dir)
    except OSError as exc:
        parser.error(f"could not open the data folder {args.data_dir}: {exc.strerror}")
    if not sessions:
        parser.error(f"no matching EEG####.CSV and SEN####.CSV files in {args.data_dir}")
    # One local request at a time keeps the single-recording cache consistent.
    with HTTPServer(("127.0.0.1", 0), make_handler(sessions)) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Open {url} to view your recording. Press Ctrl+C here to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
