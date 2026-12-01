# BME 462 EEG event logger

Open `BME462_Event_Logger.ino` from this folder in Arduino IDE. This is a new sketch based on Maya's RP2040 multisensor sketch. The frozen detector from the BME 462 montage study now drives the external D5 LED and the event recorder. Each alert marks a candidate absence-like EEG pattern. Temperature, humidity, and optical pulse are recorded as context.

## Board and setup

- Select **Adafruit Feather RP2040 Adalogger** under the Earle Philhower **Raspberry Pi Pico/RP2040/RP2350** core, version **6.3.2**. Install **SparkFun MAX3010x Pulse and Proximity Sensor Library 1.1.2**. Use the core's bundled SdFat.
- Preserve Maya's wiring. Connect the EXG Pill output through the existing divider to A0 within the 0–3.3 V ADC range. The external alert LED is D5, with its series resistor. SDA is GPIO2 and SCL is GPIO3. Keep the built-in SD slot pins reserved. Maintain the lab's approved isolation for any worn recordings.
- Keep the board still at startup while the accelerometer estimates gravity. Set `MONTAGE_ID` in `SDLogger.h` to match the actual connections before uploading. The shipped label is `Fp1-Fp2`. Both electrode pairs use the same coefficients.
- Open Serial Monitor at **115200 baud**. With a mounted card, event mode displays `ARMED, EVENT ONLY`. The onboard red LED blinks slowly when armed, quickly while writing an event, and is steady after a clean stop. A fast error blink is accompanied by a serial error message.

## Capture and review

The firmware always samples EEG at 250 Hz. In normal mode it holds 10 seconds of context in RAM and writes no recordings while waiting for an alert. A valid motion reading of at least **0.06 g RMS over the latest 500 ms window** blocks a new alert. One quiet window clears the motion block, and the EEG needs three new qualifying decisions. The EEG detector continues when motion readings are unavailable and records that fact.

A clip starts 10 seconds before its first alert when history is available and ends 10 seconds after the last alert clears. Closely spaced alerts can share a clip so their context is preserved. Each rising edge has its own `trigger_index` within that clip. On an existing card the firmware scans for the highest numbered event, including partial files, and resumes above it.

| File | Contents |
|---|---|
| `EVT0001_EEG.CSV` | Raw EEG ADC counts, sample index, timestamp, detector score at 8 decisions per second, quality and motion flags, alert state, and trigger markers. |
| `EVT0001_SEN.CSV` | Motion RMS, optical pulse and quality flags, temperature, relative humidity, and timestamps. Snapshots target 25 Hz. The individual sensors refresh at their own rates. |
| `EVT0001.TXT` | Model, electrode pair, trigger time, alert count, and save status. `complete=1` means the writer closed both CSVs. Check the short-history, lost-history, manual-stop, and acquisition-drop fields for data coverage. A missing or unfinished TXT means the clip's save status is unknown. |

Both CSVs use the same microsecond clock. `relative_us=0` is the first alert. Open **`View_Event.html`** locally in a browser and select the matching EEG CSV, sensor CSV, and event TXT together. It plots the five traces on the same clock and marks every alert start. ADC counts are uncalibrated. Unavailable pulse or other sensor estimates appear as gaps.

| Serial command | Effect |
|---|---|
| `s` or hold BOOT for a short moment | Stop SD recording and save any open clip, marking an early stop if applicable. Wait for `STOPPED - safe to remove card` or the steady red LED before powering down and removing the card. |
| `r` | Re-arm event-only recording after stopping. |
| `b` | Start continuous bench logging after stopping. It produces an `EEGxxxx.CSV` and `SENxxxx.CSV` pair so the team can inspect missed or motion-blocked candidates. Use `s`, then `r` to return to event mode. |
| `m` / `e` / `p` | Readable status, raw EEG plot, or combined sensor plot. The view does not change what is saved. |

## Verification

- The sketch compiled and linked against the exact 6.3.2 Adalogger core and SparkFun library 1.1.2. Build size was **103,096 bytes of flash**. The compiler reported **198,972 bytes of static RAM** and **63,172 bytes remaining** under its memory limit. The only source warnings in this build came from the unchanged SparkFun library.
- Host C++ replay matched every Python decision state on the generated 250 Hz replays, the same replay with ADC quantization and separately with a sample gap, Maya's still and blink controls, and the full selected Temple record on both electrode pairs after resampling to 250 Hz. Both generated bursts alerted. Maya's controls produced zero alerts. With simulated motion blocking the first generated event, only the second alerted.
- The in-memory SD mock verified zero writes while idle, shared pre/post windows for nearby alerts, separate later events, timestamps and CSV column counts, numbering after remount, bench mode, early stop, buffer overrun, and mount/write/sync/close failures. The offline viewer displayed a mocked 28-second clip with two alert markers and all five traces.
- No Adalogger was connected during this work. Physical upload, LED timing, sustained sampling under SD load, and physical card recovery still need a bench check. The 0.06 g threshold is the existing cap starting value. The movement gate's effect on labeled seizures during movement remains unmeasured.

For the first physical check, use an off-body input and a sacrificial test card. Confirm arm creates no event files at rest. Exercise a known positive input, wait for the post-alert interval, stop, and check the two CSVs and completion TXT in the viewer. Repeat with the motion gate blocked and then with two nearby positives. Check the reported drop counters and the CSV sample-index continuity while writing.

The `validation` directory contains host tests and the constants export script. The mock logger is self-contained. The Python parity test requires the original BME 462 workspace and approved local recordings, which are separate from this ZIP.

```sh
c++ -std=c++17 -Ivalidation/mock -I. validation/logger_test.cpp -o /tmp/bme462-logger-test
/tmp/bme462-logger-test
python validation/compare_reference.py "/path/to/BME 462"
```
