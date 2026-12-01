# EEG and multisensor SD recording

This is a separate SD-logging version of the working `Sensors_With_EEG_RP2040` sketch. Keep `Sensors_With_EEG_RP2040_SD.ino` and `SDLogger.h` in the same folder. The original sketch is preserved.

## Step-by-step first recording

1. Disconnect the electrodes for the initial hardware/card test. Power off the Adalogger.
2. Use a microSD card formatted as FAT32. Back up its contents before formatting, since formatting erases them. Insert it into the Adalogger's built-in slot. No extra SD wires are needed.
3. Open `Sensors_With_EEG_RP2040_SD.ino` in Arduino IDE. Both the `.ino` and `SDLogger.h` tabs should be present.
4. Select **Adafruit Feather RP2040 Adalogger** from the **Earle Philhower RP2040 package** and select its USB port. This version compiles with core **6.3.2**, its bundled **SdFat 2.3.1**, and **SparkFun MAX3010x Pulse and Proximity Sensor Library 1.1.2**. No additional SD library is needed with that installed core. If `SdFat.h` is missing, check the selected board/core before installing another library.
5. Click Verify, then Upload. Allow a few seconds for startup. Keep the board still while the movement baseline initializes. Every reset/power-up automatically starts a fresh recording when the card initializes; it does not wait for Serial Monitor or for the passing conditions.
6. Open **Serial Monitor at 115200 baud**. Monitor mode is the default. Look for `SD: RECORDING EEG0000.CSV + SEN0000.CSV`. Your session number may differ if files already exist. Check `EEG timer: OK`, `SD queue drops: 0`, and `EEG acquisition/plot drops: 0/0`. Missing electrodes or other sensors do not prevent recording; sensor validity flags identify unavailable readings.
7. Record for 10–20 seconds for the first test. Send **s** in Serial Monitor and press Enter. Wait for **SD: STOPPED - safe to remove card**. Alternatively, hold the board's **BOOT** button for about half a second, release it, and wait for the small onboard red D13 LED to become steadily lit. Press BOOT by itself during normal operation; do not press RESET or reconnect power while holding BOOT.
8. After STOPPED/the steady red LED, power off and remove the card. Use a card reader to copy both CSV files to your computer. The Adalogger does not expose the recording card as a USB drive in this sketch. An `RPI-RP2` bootloader drive is not your recording card.
9. Check that both files contain a header and data rows. EEG timestamps should generally advance by about 4000 microseconds, with consecutive sample indices. The sensor snapshot file should generally advance by about 40000 microseconds. Inspect all drop counters and validity columns before interpreting the data.
10. With the card still inserted, send **r** after stopping to start another pair of files. If you removed the card, power off before reinserting it; the next power-up starts another recording. Never reset, remove the card, or disconnect power during recording or saving.

## Commands and indicators

| Command | Action |
| --- | --- |
| `m` | Readable sensor and SD status, once per second |
| `e` | Raw EEG only at 250 Hz in Serial Plotter; SD recording continues |
| `p` | Combined 25 Hz Serial Plotter preview; SD recording continues |
| `s` | Stop logging, drain queued data, sync/close files, switch to Monitor mode |
| `r` | After STOPPED or ERROR, attempt a fresh session; switch to Monitor mode |

The small onboard red **D13** LED blinks slowly during recording, rapidly while saving or in error, and stays on after a successful stop. It is off while initializing. If blinking continues after a stop request, read Serial Monitor. D13 is reserved for SD status. The external **D5** LED retains the sensor condition rule. The RGB NeoPixel is not used.

BOOT provides a stop button for computer-free use. After successful initialization, a slow red blink indicates recording. Hold BOOT for about half a second and wait for steady red before switching off power. If initialization fails, the LED blinks fast; no valid recording is confirmed. USB independence does not itself establish electrode isolation; use the properly isolated power arrangement for any measurements on a person.

## Files and timing

Each recording gets two matching, newly created files:

- `EEG0000.CSV`: acquisition timestamp in microseconds, sample index, raw 12-bit EEG, acquisition timing/overflow event counter, and SD queue drop counter. EEG is sampled at a target 250 Hz. Sample indices and acquisition counters run from boot and do not reset between sessions started with `r`.
- `SEN0000.CSV`: timestamp, movement RMS, temperature F, humidity %, HR BPM and interval, IR AC, raw IR/red, freshness/contact/availability/stability flags, sensor initialization flags, external LED/condition state, acquisition/plot/SD drop counters. These are snapshots at a target 25 Hz; individual sensors update at their original rates, so repeated values are expected. `nan` means unavailable; interpret values together with flags.

Filenames advance to `0001`, `0002`, etc. Existing files are never deliberately overwritten. Both timestamps use the same 64-bit microsecond clock since boot, not calendar date/time. File dates are not a reliable measurement timestamp. SD queue counters reset per session. No recording starts until both files and their headers have been successfully created; samples during initialization are not backfilled.

Recording is continuous and independent of display mode, passing conditions, or whether a computer is connected. Pressing `s` stops SD logging only; sensor processing and the external event LED continue. When no serial host is connected, readable summaries are skipped. If streaming in Plotter, display drops can occur independently of SD logging.

## Preserved settings and wiring

The source sketch on disk had the following current thresholds, which this version preserves:

- Movement <0.06 g RMS
- Temperature >70 F
- Humidity >20%
- Available smoothed HR >70 BPM
- All readings must pass the original freshness/validity rules; five continuous seconds activate the external LED, with its original three-second hold.

These humidity and HR settings differ from the earlier discussed 40% and 80 BPM. They are near the top of the `.ino` if you want to change them. EEG remains display-only and does not contribute to the conditions. No SpO2 calculation is added.

Keep the existing A0 EEG signal divider, SDA GPIO2, SCL GPIO3, and D5 external event LED wiring. The built-in SD slot uses GPIO18/19/20/23 through the `SPI1` software object; do not attach other devices to those internal pins. The ADC stays exclusively owned by the EEG timer. All external signal inputs must remain within the Adalogger's 3.3 V limits.

## Buffering, errors and removal

Sensors, EEG sample handling, USB and the event rule stay on core 0. Core 1 owns SD access exclusively. A single-producer/single-consumer queue holds up to 1023 combined records (about 3.7 seconds at the target rates). Writes use separate 4 KiB buffers and sync both files approximately once a second. The producer never waits for SD space: overflow increments `SD queue drops` and drops the new log record. Storage stalls are finite-buffered, not guaranteed lossless. Acquisition timing is still subject to real hardware testing.

A normal stop drains the queue, writes buffers, syncs and closes both files before reporting STOPPED. Sudden power loss can lose pending data and can corrupt files despite periodic syncing. Do not remove the card in RECORDING or SAVING. If a write or close fails, STOPPED is not reported.

SD errors leave sensors running and appear in Monitor mode:

| Error | Meaning |
| --- | --- |
| 1 | Card initialization failed: check insertion, format and power |
| 2 | No free session number from 0000 to 9999 |
| 3 | Could not create the file pair |
| 4 | Write, sync, formatting/buffering or close failed; check card space/power/card health |

After an error, inspect the card with power off. A partial file can remain, and the next recording will skip that number. To retry without removing the card, send `r` after resolving the cause. An error does not guarantee that earlier data was saved.

## Verification

Compilation passes for Philhower core 6.3.2 with the libraries above. Host simulation checks file headers and column counts, unique session creation, queue overflow, concurrent queue order, stop/drain, and card initialization/write/sync/close error handling. Physical SD access, BOOT/LED behavior, power integrity, sensor operation and sustained 250 Hz timing have not been tested on the user's board; complete the short first recording before longer runs.

[Adafruit SD slot setup](https://learn.adafruit.com/adafruit-feather-rp2040-adalogger/sd-card-2) · [Philhower multicore support](https://arduino-pico.readthedocs.io/en/latest/multicore.html)

## Raw EEG only

The SD sketch no longer computes, saves or plots filtered EEG. Existing CSV files on your card are preserved and may still contain the earlier filtered column. Upload the updated sketch to create new recordings with raw EEG only. To plot, send `e` from Serial Monitor, close Monitor and open Serial Plotter at 115200 baud. If the board resets, send `e` again. `p` shows raw EEG plus other sensors at 25 Hz; `m` returns to readable status. SD recording continues in all three display modes.
