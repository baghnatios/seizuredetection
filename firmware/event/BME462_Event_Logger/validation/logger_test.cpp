#include <algorithm>
#include <cassert>
#include <cstdio>
#include <fstream>
#include <sstream>
#include "EEGDetector.h"
#include "EventCapture.h"

static void drain() {
  while ((logHead.load() != logTail.load() || stopLogRequested.load()) &&
         (logState.load() == LOG_RECORDING || logState.load() == LOG_STOPPING)) loop1();
}

static void simulate(EventCapture &capture, unsigned from, unsigned to,
                     bool dispatch = true, unsigned stop = 0) {
  for (unsigned tick=from;tick<=to;++tick) {
    msNow=tick*4;
    LogRecord r={};
    r.timestampUs=1000000ULL+tick*4000ULL;
    r.type=LOG_EEG;
    r.sequence=tick+1;
    r.raw=1800+tick%350;
    r.score=8600;
    r.decision=D_MOTION_AVAILABLE|D_VALID|D_READY;
    const unsigned rises[] = {3000,4750,8000};
    const unsigned falls[] = {3500,5000,8250};
    bool falling=false;
    for (unsigned k=0;k<3;++k) {
      if (tick==rises[k]) r.decision |= D_TRIGGER;
      if (tick>=rises[k] && tick<falls[k]) r.led=1;
      falling |= tick==falls[k];
    }
    capture.eeg(r,falling);
    if (tick%10==0) {
      r.type=LOG_SENSORS;
      r.movement=.004f + .0001f*(tick%21);
      r.temperature=71.0f+.001f*(tick%150);
      r.humidity=22.4f+.002f*(tick%125);
      r.bpm=70+tick%6;
      r.flags=1|2|4|8|16|32;
      capture.sensor(r);
    }
    capture.pump(r.timestampUs,r.acquisitionDrops,stop && tick>=stop);
    if (dispatch) drain();
  }
}

static void checkRows(const std::string &csv, unsigned rows, int relativeIndex,
                      long first, long last, unsigned triggers = 0) {
  std::istringstream input(csv);
  std::string line;
  assert(std::getline(input,line));
  const auto fieldCount = std::count(line.begin(),line.end(),',')+1;
  unsigned count=0, seen=0;
  long prior=first-1;
  while(std::getline(input,line)) {
    std::istringstream fields(line);
    std::string cell;
    long rel=0;
    int i=0;
    for (;std::getline(fields,cell,',');++i) {
      if (i==relativeIndex) rel=std::stol(cell);
      if (relativeIndex==5 && i==12 && cell=="1") ++seen;
    }
    assert(i==fieldCount);
    assert(rel>prior);
    if (!count) assert(rel==first);
    prior=rel;
    ++count;
  }
  assert(count==rows && prior==last && seen==triggers);
}

int main(int argc, char **argv) {
  MotionGate gate;
  gate.observe(true,0.059f); assert(!gate.blocked());
  gate.observe(true,0.06f); assert(gate.blocked());
  gate.observe(false,0); assert(!gate.available() && !gate.blocked());

  // With an orphan numbered 7, normal arm must not create a file. The first
  // two alerts overlap and produce two markers, the third gets another clip.
  files["EVT0007_EEG.CSV"] = "orphan";
  setup1();
  assert(logState.load()==LOG_RECORDING && files.size()==1 && !fileOpen.load());
  static EventCapture first;
  simulate(first,0,2999);
  assert(files.size()==1);
  simulate(first,3000,11000);
  assert(files.size()==7);
  assert(files.at("EVT0007_EEG.CSV")=="orphan");
  checkRows(files.at("EVT0008_EEG.CSV"),7001,5,-10000000,18000000,2);
  checkRows(files.at("EVT0008_SEN.CSV"),701,23,-10000000,18000000);
  assert(files.at("EVT0008.TXT").find("alerts=2\n")!=std::string::npos);
  assert(files.at("EVT0008.TXT").find("history_lost=0\n")!=std::string::npos);
  assert(files.at("EVT0008.TXT").find("complete=1\n")!=std::string::npos);
  assert(files.at("EVT0009.TXT").find("alerts=1\n")!=std::string::npos);
  checkRows(files.at("EVT0009_EEG.CSV"),5251,5,-10000000,11000000,1);
  if (argc == 2) {
    for (auto name : {"EVT0008_EEG.CSV", "EVT0008_SEN.CSV", "EVT0008.TXT"})
      std::ofstream(std::string(argv[1]) + "/" + name) << files.at(name);
  }

  setup1(); // Reset and remount the same card.
  assert(nextClipId==10);
  static EventCapture truncated;
  simulate(truncated,2400,3350,true,3300);
  loop1();
  assert(logState.load()==LOG_STOPPED);
  assert(files.at("EVT0010.TXT").find("manual_stop=1")!=std::string::npos);
  assert(files.at("EVT0010.TXT").find("prehistory_short=1")!=std::string::npos);

  benchRequested.store(true); startLogRequested.store(true); loop1();
  assert(files.count("EEG0000.CSV") && files.count("SEN0000.CSV"));
  simulate(truncated,11001,11200,true,11199);
  loop1();
  assert(logState.load()==LOG_STOPPED);
  assert(files.at("EEG0000.CSV").find("45004000")!=std::string::npos);

  benchRequested.store(false); startLogRequested.store(true); loop1();
  static EventCapture backlog;
  simulate(backlog,0,2999);
  simulate(backlog,3000,5200,false);
  drain();
  simulate(backlog,5201,7700);
  assert(files.at("EVT0011.TXT").find("history_lost=1")!=std::string::npos);

  static EventCapture failed;
  simulate(failed,0,2999);
  simulate(failed,3000,3001);
  writeOK=false;
  simulate(failed,3002,3254);
  assert(logState.load()==LOG_ERROR && !fileOpen.load());
  assert(!files.count("EVT0012.TXT"));
  writeOK=true;
  startLogRequested.store(true); loop1();
  assert(logState.load()==LOG_RECORDING && nextClipId==13);
  static EventCapture syncFailed;
  simulate(syncFailed,0,3001);
  syncOK=false;
  simulate(syncFailed,3002,3500);
  assert(logState.load()==LOG_ERROR && !files.count("EVT0013.TXT"));
  syncOK=true;
  startLogRequested.store(true); loop1();
  static EventCapture closeFailed;
  simulate(closeFailed,0,7470);
  closeOK=false;
  simulate(closeFailed,7471,7510);
  assert(logState.load()==LOG_ERROR && !files.count("EVT0014.TXT"));
  closeOK=true;
  mountOK=false;
  setup1();
  assert(logState.load()==LOG_ERROR && logErrorCode.load()==1);
  puts("Motion threshold, no idle writes, pre/post windows, overlapping alerts, ID recovery, bench mode, truncation, queue backlog and SD failure: PASS");
}
