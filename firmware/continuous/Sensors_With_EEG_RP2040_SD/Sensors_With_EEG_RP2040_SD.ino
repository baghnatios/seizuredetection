// Adafruit Feather RP2040 Adalogger multisensor sketch with EEG on A0.
// Requires Earle Philhower RP2040 core. All inputs must be 0-3.3 V.
// Native 12-bit EEG ADC counts: 0-4095. Buffered SD logging runs on core 1.
// Send s to stop/save, r for a new recording, m for recording status.
// Default is Monitor mode; send e for raw EEG at 250 Hz in Serial Plotter.
// Send p for the combined 25 Hz sensor preview; m for readable sensor summaries.
// EEG is display-only: no EEG RMS or EEG event threshold is implemented.
// Serial Plotter at 115200 baud: select IR_AC and Beat_accepted for pulse viewing.
// Also streams movement RMS, temperature F, humidity %, median HR/interval,
// LED state and Conditions_passing (1=all four pass, 0=not passing).
// Send m in Serial Monitor for a readable summary; p returns to plot mode.
// HR_BPM is based on the median of up to 5 accepted intervals.
// Conditions_passing reflects the current thresholds as soon as readings are available.
// LED turns on after all thresholds pass continuously for 5 seconds.
// HR consistency remains diagnostic; it does not delay the conditions flag.
// SDA=GPIO2 (SDA), SCL=GPIO3 (SCL): MPU6050=0x68, AHT20=0x38, MAX30102=0x57.
// External LED: D5 -> 220-330 ohm resistor -> anode; cathode -> GND.
// Movement threshold remains 0.06 g. This sketch does not calculate SpO2 %.
#include <Wire.h>
#include <MAX30105.h>
#include <heartRate.h>
#include <math.h>

MAX30105 ppg;
const uint8_t LED_PIN = 5; // GPIO3 is SCL; do not use it for the LED.
bool plotterMode = false; // Start in readable Monitor mode for SD status.
bool eegPlotMode = true;  // Full-rate EEG waveform is the default.
bool plotInitialized = false;
float irBaseline = 0, irAC = 0;
uint32_t lastPlot = 0;
const float TEMP_F_THRESHOLD = 70.0, HUM_THRESHOLD = 20.0, HR_THRESHOLD = 70.0;
// Accelerometer method/settings supplied by the user.
const byte MPU_ADDRESS = 0x68;
const unsigned long REPORT_INTERVAL = 500, ACCEL_INTERVAL = 20;
const float MOVEMENT_THRESHOLD = 0.06;
const uint32_t PERSIST_MS = 5000, HOLD_MS = 3000;
float gravityX = 0, gravityY = 0, gravityZ = 0;
bool gravityReady = false;
float movementSquares = 0, movementRMS = 0;
unsigned int validSamples = 0, failedSamples = 0, zeroSamples = 0;
unsigned long lastMovementReport = 0;
bool movementValid = false, isStill = false;
bool accelOK = false, ahtOK = false, ppgOK = false, ahtPending = false;
float tempF = 0, humidity = 0, bpm = 0;
bool haveAccel = false, haveTemp = false, havePPG = false, haveBeat = false;
uint32_t lastAccel = 0, lastTemp = 0, lastPPG = 0, nextAccel = 0, nextAHT = 0, ahtStarted = 0;
uint32_t rawRed = 0, rawIR = 0, sampleNumber = 0, previousBeat = 0;
uint16_t contactSamples = 0, intervals[5] = {};
uint8_t intervalCount = 0, intervalPos = 0;
bool hrValid = false, hrAvailable = false, candidate = false, eventOn = false;
uint32_t candidateSince = 0, holdUntil = 0, lastPrint = 0;
// Latch accepted HR timing events until the next 25 Hz plot row.
// Spike height is a visual marker, not a measured amplitude.
bool beatAcceptedPending = false;
bool conditionsPassing = false;

// Pico SDK repeating timer acquires EEG every 4 ms on core 0.
// Only acquisition runs in the interrupt; sample handling remains in loop().
#if !defined(ARDUINO_ADAFRUIT_FEATHER_RP2040_ADALOGGER)
#error "Select Adafruit Feather RP2040 Adalogger with the Earle Philhower core."
#endif
#include <hardware/adc.h>
#include <hardware/sync.h>
#include <pico/time.h>
#include <stdio.h>
#include "SDLogger.h"

repeating_timer_t eegTimer;
bool eegAcquisitionOK = false;
uint32_t eegPreviousUs = 0;

const uint8_t EEG_RING_SIZE=64;
volatile uint16_t eegRing[EEG_RING_SIZE];
volatile uint64_t eegTimes[EEG_RING_SIZE];
volatile uint32_t eegSequences[EEG_RING_SIZE];
volatile uint8_t eegHead=0,eegTail=0;
volatile bool eegGap=false;
volatile uint32_t eegSamplesAcquired=0;
volatile uint32_t eegAcquisitionDrops=0;
uint16_t eegRaw=0;
bool eegHaveSample=false;
uint32_t eegLastData=0;
uint32_t eegProcessed=0,eegPlotDrops=0;

struct EEGPlotSample {uint16_t raw;};
EEGPlotSample eegPlotQueue[16];
uint8_t eegPlotHead=0,eegPlotTail=0;

// ADC is owned exclusively by this callback after beginEEG().
// Do not add analogRead(), analogReadTemp(), or ADC use on core 1.
bool acquireEEG(repeating_timer_t *) {
  uint64_t timestamp = time_us_64();
  uint32_t now = (uint32_t)timestamp;
  uint32_t elapsed = now - eegPreviousUs;
  // Reject rapid catch-up callbacks after an interrupt stall.
  if (elapsed < 2000) {
    eegGap = true;
    ++eegAcquisitionDrops;
    return true;
  }
  if (elapsed > 6000) {
    eegGap = true;
    ++eegAcquisitionDrops;
  }
  eegPreviousUs = now;
  uint16_t raw = adc_read(); // 12-bit: 0-4095, nominal 0-3.3 V.
  ++eegSamplesAcquired;
  uint8_t next = (eegHead + 1) & (EEG_RING_SIZE - 1);
  if (next == eegTail) {
    eegGap = true;
    ++eegAcquisitionDrops;
    return true;
  }
  eegRing[eegHead] = raw;
  eegTimes[eegHead] = timestamp;
  eegSequences[eegHead] = eegSamplesAcquired;
  eegHead = next;
  return true;
}
void beginEEG() {
  adc_init();
  adc_gpio_init(A0); // A0 = GPIO26 = ADC channel 0 on this board.
  adc_select_input(0);
  eegHead = eegTail = 0;
  eegGap = false;
  eegPreviousUs = time_us_32();
  // Negative interval sets a start-to-start period, avoiding conversion-time drift.
  eegAcquisitionOK = add_repeating_timer_us(-4000, acquireEEG, nullptr, &eegTimer);
}
void serviceEEG() {
  bool gap=false;
  uint32_t irqState = save_and_disable_interrupts();
  gap=eegGap;
  if(gap) {eegTail=eegHead;eegGap=false;}
  restore_interrupts(irqState);
  if(gap) {eegHaveSample=false;eegPlotHead=eegPlotTail=0;}
  while(eegTail!=eegHead) {
    uint16_t raw=eegRing[eegTail];
    uint64_t sampleTime=eegTimes[eegTail];
    uint32_t sequence=eegSequences[eegTail];
    eegTail=(eegTail+1)&(EEG_RING_SIZE-1);
    eegRaw=raw;eegHaveSample=true;eegLastData=millis();++eegProcessed;
    LogRecord record = {};
    record.type = LOG_EEG;
    record.timestampUs = sampleTime;
    record.sequence = sequence;
    record.raw = raw;
    record.acquisitionDrops = eegAcquisitionDrops;
    enqueueLog(record);
    if(plotterMode && eegPlotMode) {
      uint8_t next=(eegPlotHead+1)&15;
      if(next==eegPlotTail) ++eegPlotDrops;
      else {eegPlotQueue[eegPlotHead]={raw};eegPlotHead=next;}
    }
  }
}
void streamEEGPlot() {
  if(!plotterMode || !eegPlotMode || eegPlotHead==eegPlotTail) return;
  EEGPlotSample frame=eegPlotQueue[eegPlotTail];
  char line[80];
  int n=snprintf(line,sizeof(line),"EEG_raw:%u\n", (unsigned int)frame.raw);
  // Send complete rows only, with no waiting that could block sensor servicing.
  if(n>0 && n<(int)sizeof(line) && Serial.availableForWrite()>=n) {
    Serial.write((const uint8_t*)line,n);eegPlotTail=(eegPlotTail+1)&15;
  }
}

void serialCommands() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c=='s' || c=='S') {
      stopLogRequested.store(true);
      plotterMode = false;
      eegPlotHead = eegPlotTail = 0;
    }
    if (c=='r' || c=='R') {
      LogState state = logState.load();
      if (state == LOG_STOPPED || state == LOG_ERROR) startLogRequested.store(true);
      plotterMode = false;
      eegPlotHead = eegPlotTail = 0;
    }
    if(c=='e' || c=='E' || c=='p' || c=='P' || c=='m' || c=='M') {
      eegPlotHead=eegPlotTail=0;
      // Queued rows are discarded; already-transmitted rows are complete.
      plotterMode=(c!='m' && c!='M');
      eegPlotMode=(c=='e' || c=='E');
    }
  }
}
void plotPPG() {
  uint32_t now = millis();
  if (!Serial || !plotterMode || eegPlotMode || now - lastPlot < 40) return;
  lastPlot = now;
  bool pulseFresh = havePPG && now - lastPPG <= 200;
  bool contact = pulseFresh && rawIR >= 50000 && rawIR < 260000 && rawRed < 260000;
  bool movementFresh = haveAccel && now - lastAccel <= 200 && movementValid
                       && now - lastMovementReport <= 600;
  bool envFresh = haveTemp && now - lastTemp <= 6000;
  bool pulseAvailable = pulseFresh && hrAvailable;
  float displayedBPM = pulseAvailable ? bpm : 0;
  // Interval corresponds to the smoothed HR, rather than the latest raw interval.
  float displayedInterval = pulseAvailable ? 60000.0 / bpm : 0;
  bool acceptedMarker = beatAcceptedPending;
  beatAcceptedPending = false;

  // Numeric placeholders are 0 for missing data. Monitor mode explains N/A.
  bool eegFresh=eegHaveSample && now-eegLastData<=200;
  uint16_t rawSnapshot=eegRaw;
  Serial.print(F("EEG_raw:"));Serial.print(eegFresh?rawSnapshot:0);
  serviceEEG();
  Serial.print(F("\tIR_AC:"));
  Serial.print(contact ? (long)irAC : 0);
  Serial.print(F("\tBeat_accepted:"));
  Serial.print(acceptedMarker ? 500 : 0);
  Serial.print(F("\tMovement_RMS_g:"));
  Serial.print(movementFresh ? movementRMS : 0, 3);
  Serial.print(F("\tTemp_F:"));
  Serial.print(envFresh ? tempF : 0, 1);
  Serial.print(F("\tHumidity_pct:"));
  Serial.print(envFresh ? humidity : 0, 1);
  serviceEEG();
  streamEEGPlot();
  servicePulse();
  Serial.print(F("\tHR_BPM:"));
  Serial.print(displayedBPM, 1);
  Serial.print(F("\tHR_interval_ms:"));
  Serial.print(displayedInterval, 0);
  Serial.print(F("\tEvent_LED:"));
  Serial.print(eventOn ? 1 : 0);
  Serial.print(F("\tConditions_passing:"));
  Serial.println(conditionsPassing ? 1 : 0);
}


bool readBytes(byte address, byte reg, byte *data, byte count) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {  //0 = transmission succeeded
    return false;                          //stop if transmission failed
  }
  byte received = Wire.requestFrom(address, count);     //count bytes arrived
  if (received != count || Wire.available() < count) {  //reject read if expected num of bytes did not arrive
    while (Wire.available()) Wire.read();               //remove incomplete data in buffer
    return false;
  }
  for (byte i = 0; i < count; i++) {
    data[i] = Wire.read();  //copy each byte into array
  }
  return true;  //all bytes read successfully
}

bool writeByte(byte address, byte reg, byte value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool checkRegister(byte reg, byte expected) {
  byte value;
  return readBytes(MPU_ADDRESS, reg, &value, 1)
         && value == expected;
}

int16_t signed16(const byte *data, byte index) {
  return (int16_t)(((uint16_t)data[index] << 8)
                   | data[index + 1]);
}

bool initializeMPU() {
  byte identity;                                   //storage for the sensor's identification value.
  if (!readBytes(MPU_ADDRESS, 0x75, &identity, 1)  //read whoami register
      || identity != 0x68) {
    return false;
  }
  if (!writeByte(MPU_ADDRESS, 0x6B, 0x80)) return false;  //reset
  delay(200);
  //wake sensor, select x-axis gyroscope clock reference
  if (!writeByte(MPU_ADDRESS, 0x6B, 0x01)) return false;
  //enable all acceleration and gyro axes.
  if (!writeByte(MPU_ADDRESS, 0x6C, 0x00)) return false;
  //acceleration range: +/-8 g. 4096 raw units = 1g
  if (!writeByte(MPU_ADDRESS, 0x1C, 0x10)) return false;
  //gyro range: +/-1000 degrees/second.
  if (!writeByte(MPU_ADDRESS, 0x1B, 0x10)) return false;
  //low-pass filter and 100 Hz internal sample rate.
  if (!writeByte(MPU_ADDRESS, 0x1A, 0x03)) return false;
  if (!writeByte(MPU_ADDRESS, 0x19, 0x09)) return false;
  delay(200);
  //read back every configured register
  return checkRegister(0x6B, 0x01)
         && checkRegister(0x6C, 0x00)
         && checkRegister(0x1C, 0x10)
         && checkRegister(0x1B, 0x10)
         && checkRegister(0x1A, 0x03)
         && checkRegister(0x19, 0x09);
}

bool ahtCommand(uint8_t cmd, uint8_t a, uint8_t b) {
  Wire.beginTransmission(0x38);
  Wire.write(cmd);
  Wire.write(a);
  Wire.write(b);
  return Wire.endTransmission() == 0;
}
void resetPulse() {
  intervalCount = intervalPos = 0;
  haveBeat = false;
  hrValid = hrAvailable = false;
  bpm = 0;
  contactSamples = 0;
}
void recordBeat() {
  if (!haveBeat) {
    previousBeat = sampleNumber;
    haveBeat = true;
    beatAcceptedPending = true;  // First accepted beat anchors the next interval.
    return;
  }
  uint32_t dt = sampleNumber - previousBeat;
  if (dt < 28) {
    intervalCount = intervalPos = 0;
    hrValid = hrAvailable = false;
    bpm = 0;
    return;
  }
  previousBeat = sampleNumber;
  if (dt > 200) {
    intervalCount = intervalPos = 0;
    hrValid = hrAvailable = false;
    bpm = 0;
    return;
  }
  beatAcceptedPending = true;  // This beat supplies an accepted HR interval.
  intervals[intervalPos] = (uint16_t)dt;
  intervalPos = (intervalPos + 1) % 5;
  if (intervalCount < 5) ++intervalCount;
  // Publish an estimate immediately; stability is assessed separately.
  hrAvailable = true;
  uint16_t sorted[5];
  for (uint8_t i = 0; i < intervalCount; ++i) sorted[i] = intervals[i];
  for (uint8_t i = 1; i < intervalCount; ++i) {
    uint16_t a = sorted[i];
    uint8_t j = i;
    while (j && sorted[j - 1] > a) {
      sorted[j] = sorted[j - 1];
      --j;
    }
    sorted[j] = a;
  }
  float median = sorted[intervalCount / 2];
  if (intervalCount % 2 == 0) median = (sorted[intervalCount / 2 - 1] + median) / 2.0;
  bpm = 6000.0 / median;
  hrValid = intervalCount == 5 && sorted[0] * 5 >= median * 4 && sorted[4] * 5 <= median * 6;
}
void servicePulse() {
  if (!ppgOK) return;
  uint32_t now = millis();
  uint16_t received = ppg.check();
  if (received >= 4 || (received && now - lastPPG > 100)) {
    while (ppg.available()) ppg.nextSample();
    ppg.clearFIFO();
    resetPulse();
    plotInitialized = false;
    lastPPG = now;
    return;
  }
  if (received) {
    lastPPG = now;
    havePPG = true;
  }
  while (ppg.available()) {
    rawRed = ppg.getFIFORed();
    rawIR = ppg.getFIFOIR();
    ppg.nextSample();
    ++sampleNumber;
    if (!plotInitialized) {
      irBaseline = rawIR;
      irAC = 0;
      plotInitialized = true;
    }
    // Display filter only: slow DC removal, then ~5 Hz low-pass at 100 Hz.
    irBaseline += 0.01 * ((float)rawIR - irBaseline);
    irAC += 0.3 * ((float)rawIR - irBaseline - irAC);
    bool beat = checkForBeat(rawIR);
    if (rawIR < 50000 || rawIR >= 260000 || rawRed >= 260000) {
      resetPulse();
      plotInitialized = false;
    } else if (contactSamples < 300) {
      ++contactSamples;
    } else {
      if (beat) recordBeat();
      if (haveBeat && sampleNumber - previousBeat > 250) resetPulse();
    }
  }
  if (now - lastPPG > 200) {
    resetPulse();
    plotInitialized = false;
  }
}
void sampleMovement() {
  byte data[6];  //6 bytes, two for each axis
  //read acceleration data beginning at register 0x3B.
  if (!readBytes(MPU_ADDRESS, 0x3B, data, 6)) {
    failedSamples++;
    return;
  }
  //convert each pair of bytes into a signed raw axis measurement
  int16_t rawX = signed16(data, 0);
  int16_t rawY = signed16(data, 2);
  int16_t rawZ = signed16(data, 4);
  if (rawX == 0 && rawY == 0 && rawZ == 0) {
    zeroSamples++;
    return;
  }
  //convert raw values to g using the configured +/-8 g range
  float x = rawX / 4096.0;
  float y = rawY / 4096.0;
  float z = rawZ / 4096.0;
  // Track the most recent usable acceleration reading.
  haveAccel = true;
  lastAccel = millis();
  //use first usable sample as initial baseline
  if (!gravityReady) {
    gravityX = x;
    gravityY = y;
    gravityZ = z;
    gravityReady = true;
  }
  const float alpha = 0.95;  //retain 95% of prev baseline in each update
  //add 5% of the new reading, making the baseline change slowly
  gravityX = alpha * gravityX + (1.0 - alpha) * x;
  gravityY = alpha * gravityY + (1.0 - alpha) * y;
  gravityZ = alpha * gravityZ + (1.0 - alpha) * z;
  //subtract the baseline to estimate changing acceleration
  float dx = x - gravityX;
  float dy = y - gravityY;
  float dz = z - gravityZ;
  //add the squared magnitude of this sample's movement.
  movementSquares += dx * dx + dy * dy + dz * dz;
  validSamples++;
}

void resetMovementWindow() {
  movementSquares = 0;
  validSamples = 0;
  failedSamples = 0;
  zeroSamples = 0;
}

void serviceAccel() {
  uint32_t now = millis();
  if (!accelOK || (int32_t)(now - nextAccel) < 0) return;
  nextAccel = now + ACCEL_INTERVAL;
  sampleMovement();
}
void updateMovementWindow() {
  uint32_t now = millis();
  if (now - lastMovementReport < REPORT_INTERVAL) return;
  bool reportGap = now - lastMovementReport > REPORT_INTERVAL + 100;
  lastMovementReport = now;
  movementRMS = validSamples > 0 ? sqrt(movementSquares / validSamples) : 0;
  // Same validity rule as the supplied code, plus rejection of a large window gap.
  movementValid = accelOK && validSamples >= 12 && zeroSamples == 0 && !reportGap;
  isStill = movementValid && movementRMS < MOVEMENT_THRESHOLD;
  if (reportGap || !isStill) candidate = false;
  resetMovementWindow();
}
uint8_t crcAHT(const uint8_t *p) {
  uint8_t crc = 0xFF;
  for (uint8_t i = 0; i < 6; ++i) {
    crc ^= p[i];
    for (uint8_t bit = 0; bit < 8; ++bit) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x31) : (uint8_t)(crc << 1);
  }
  return crc;
}
void serviceEnvironment() {
  uint32_t now = millis();
  if (!ahtOK) return;
  if (!ahtPending && (int32_t)(now - nextAHT) >= 0) {
    ahtPending = ahtCommand(0xAC, 0x33, 0);
    ahtStarted = now;
    nextAHT = now + 2000;
    return;
  }
  if (!ahtPending || now - ahtStarted < 80) return;
  ahtPending = false;
  if (Wire.requestFrom((uint8_t)0x38, (uint8_t)7) != 7) return;
  uint8_t d[7];
  for (uint8_t i = 0; i < 7; ++i) d[i] = Wire.read();
  if ((d[0] & 0x80) || !(d[0] & 8) || crcAHT(d) != d[6]) return;
  uint32_t h = ((uint32_t)d[1] << 12) | ((uint32_t)d[2] << 4) | (d[3] >> 4);
  uint32_t t = ((uint32_t)(d[3] & 15) << 16) | ((uint32_t)d[4] << 8) | d[5];
  tempF = (t * 200.0 / 1048576.0 - 50.0) * 1.8 + 32.0;
  humidity = h * 100.0 / 1048576.0;
  lastTemp = now;
  haveTemp = true;
}
void setup() {
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  Serial.begin(115200);
  pinMode(LED_BUILTIN, OUTPUT);
  pinMode(PIN_BUTTON, INPUT_PULLUP); // BOOT button: hold to stop/save recording.
  // Board variant maps Wire to I2C1 on the labeled SDA/SCL pins.
  Wire.setSDA(2);
  Wire.setSCL(3);
  Wire.begin();
  Wire.setTimeout(3, true); // Philhower API uses milliseconds.
  delay(50);
  if (!plotterMode) Serial.println(F("Keep the board still during startup."));
  accelOK = initializeMPU();
  if (accelOK) {
    // Establish gravity baseline using the user's 50 startup samples.
    for (uint8_t i = 0; i < 50; ++i) {
      sampleMovement();
      delay(20);
    }
    if (!gravityReady && !plotterMode) Serial.println(F("WARNING: no usable acceleration at startup."));
  }
  resetMovementWindow();
  lastMovementReport = millis();
  nextAccel = millis();
  ahtOK = Wire.requestFrom((uint8_t)0x38, (uint8_t)1) == 1;
  if (ahtOK && !(Wire.read() & 8)) {
    ahtOK = ahtCommand(0xBE, 8, 0);
    delay(10);
  }
  ppgOK = ppg.begin(Wire, I2C_SPEED_FAST);
  if (ppgOK) {
    ppg.setup(0x5F, 4, 2, 400, 411, 8192);
    ppg.clearFIFO();
    lastPPG = millis();
  }
  Wire.setClock(400000);
  if (!plotterMode) {
    Serial.println(F("SENSORS + EEG - 115200 baud"));
    Serial.print(F("MPU6050: "));
    Serial.println(accelOK ? F("FOUND") : F("NOT FOUND"));
    Serial.print(F("AHT20: "));
    Serial.println(ahtOK ? F("FOUND") : F("NOT FOUND"));
    Serial.print(F("MAX30102: "));
    Serial.println(ppgOK ? F("FOUND") : F("NOT FOUND"));
    Serial.println(F("Red/IR are raw optical signals. SpO2 percent is not calculated in this check."));
  }
  beginEEG();
}
// Immediate threshold flag; a separate timer confirms the LED event.
void updateEvent(bool pass, uint32_t now) {
  conditionsPassing = pass;
  if (conditionsPassing) {
    if (!candidate) {
      candidate = true;
      candidateSince = now;
    }
    if (now - candidateSince >= PERSIST_MS) {
      eventOn = true;
      holdUntil = now + HOLD_MS;
    }
  } else candidate = false;
  if (eventOn && (int32_t)(now - holdUntil) >= 0) eventOn = false;
  digitalWrite(LED_PIN, eventOn ? HIGH : LOW);
}

void loop() {
  serialCommands();
  updateLoggingLED();
  static uint32_t stopButtonSince = 0;
  if (digitalRead(PIN_BUTTON) == LOW) {
    if (!stopButtonSince) stopButtonSince = millis();
    if (millis() - stopButtonSince >= 100) stopLogRequested.store(true);
  } else stopButtonSince = 0;
  serviceEEG();
  streamEEGPlot();
  servicePulse();
  serviceAccel();
  serviceEEG();
  streamEEGPlot();
  servicePulse();
  serviceEnvironment();
  serviceEEG();
  streamEEGPlot();
  updateMovementWindow();
  uint32_t now = millis();
  bool accelFresh = haveAccel && now - lastAccel <= 200;
  bool envFresh = haveTemp && now - lastTemp <= 6000;
  bool pulseFresh = havePPG && now - lastPPG <= 200;
  bool still = accelFresh && movementValid && isStill && now - lastMovementReport <= 600;
  bool warm = envFresh && tempF > TEMP_F_THRESHOLD;
  bool humid = envFresh && humidity > HUM_THRESHOLD;
  bool fast = pulseFresh && hrAvailable && bpm > HR_THRESHOLD;

  updateEvent(still && warm && humid && fast, now);
  logSensorSnapshot(now);
  plotPPG();
  if (plotterMode || !Serial || now - lastPrint < 1000) return;
  lastPrint = now;
  bool pulseAvailable = pulseFresh && hrAvailable;
  bool eegFresh=eegHaveSample && now-eegLastData<=200;
  Serial.print(F("EEG raw: "));
  if(eegFresh) Serial.print(eegRaw);else Serial.print(F("N/A"));
  Serial.print(F(" | "));
  bool movementFresh = accelFresh && movementValid && now - lastMovementReport <= 600;
  Serial.print(F("Pulse[IR_AC]: "));
  if (pulseFresh && rawIR >= 50000 && rawIR < 260000 && rawRed < 260000) Serial.print(irAC, 0);
  else Serial.print(F("N/A"));
  Serial.print(F(" | Movement[g RMS]: "));
  if (movementFresh) Serial.print(movementRMS, 3);
  else Serial.print(F("N/A"));
  Serial.print(F(" | Temp[F]: "));
  if (envFresh) Serial.print(tempF, 1);
  else Serial.print(F("N/A"));
  Serial.print(F(" | Humidity[%]: "));
  if (envFresh) Serial.print(humidity, 1);
  else Serial.print(F("N/A"));
  // Snapshot HR before servicing the FIFO again.
  float displayedBPM = pulseAvailable ? bpm : 0;
  bool stable = pulseFresh && hrValid;
  serviceEEG();
  streamEEGPlot();
  servicePulse();
  Serial.print(F(" | HR[BPM]: "));
  if (pulseAvailable) {
    Serial.print(displayedBPM, 1);
    Serial.print(stable ? F(" stable") : F(" provisional"));
    Serial.print(F(" | Interval[ms]: "));
    Serial.print(60000.0 / displayedBPM, 0);
  } else Serial.print(F("N/A (acquiring/contact) | Interval[ms]: N/A"));
  Serial.print(F(" | LED: "));
  Serial.print(eventOn ? F("ON") : F("OFF"));
  Serial.print(F(" | Conditions: "));
  if (conditionsPassing) {
    if (now - candidateSince < PERSIST_MS) {
      Serial.print(F("PASSING "));
      Serial.print((now - candidateSince) / 1000.0, 1);
      Serial.print(F(" / "));
      Serial.print(PERSIST_MS / 1000.0, 1);
      Serial.print(F(" s"));
    } else Serial.print(F("PASSING - CONFIRMED"));
  } else {
    Serial.print(F("NOT PASSING ["));
    if (!still) Serial.print(F("movement "));
    if (!warm) Serial.print(F("temperature "));
    if (!humid) Serial.print(F("humidity "));
    if (!fast) Serial.print(F("HR "));
    Serial.print(']');
  }
  uint32_t adcDrops;
  uint32_t irqState = save_and_disable_interrupts();
  adcDrops=eegAcquisitionDrops;
  restore_interrupts(irqState);
  Serial.print(F(" | EEG timer: "));
  Serial.print(eegAcquisitionOK ? F("OK") : F("FAILED"));
  Serial.print(F(" | EEG acquisition/plot drops: "));
  Serial.print(adcDrops);Serial.print('/');Serial.print(eegPlotDrops);
  printLogStatus();
  Serial.println();
}

// Capture current sensor snapshots at 25 Hz independently of serial display mode.
void logSensorSnapshot(uint32_t now) {
  static uint32_t lastSensorLog = 0;
  if (now - lastSensorLog < 40) return;
  lastSensorLog = now;
  LogRecord record = {};
  record.type = LOG_SENSORS;
  record.timestampUs = time_us_64();
  bool movementFresh = haveAccel && now-lastAccel<=200 && movementValid
                       && now-lastMovementReport<=600;
  bool envFresh = haveTemp && now-lastTemp<=6000;
  bool pulseFresh = havePPG && now-lastPPG<=200;
  bool contact = pulseFresh && rawIR>=50000 && rawIR<260000 && rawRed<260000;
  bool hrFresh = pulseFresh && hrAvailable;
  // NaN means unavailable. Validity flags distinguish missing values from zeros.
  record.movement = movementFresh ? movementRMS : NAN;
  record.temperature = envFresh ? tempF : NAN;
  record.humidity = envFresh ? humidity : NAN;
  record.bpm = hrFresh ? bpm : NAN;
  record.intervalMs = hrFresh ? 60000.0f/bpm : NAN;
  record.irAC = contact ? irAC : NAN;
  record.rawIR = rawIR;
  record.rawRed = rawRed;
  record.flags = (movementFresh ? 1 : 0) | (envFresh ? 2 : 0)
    | (pulseFresh ? 4 : 0) | (contact ? 8 : 0) | (hrFresh ? 16 : 0)
    | ((pulseFresh && hrValid) ? 32 : 0) | (accelOK ? 64 : 0)
    | (ahtOK ? 128 : 0) | (ppgOK ? 256 : 0);
  record.led = eventOn;
  record.conditions = conditionsPassing;
  record.acquisitionDrops = eegAcquisitionDrops;
  record.plotDrops = eegPlotDrops;
  enqueueLog(record);
}
