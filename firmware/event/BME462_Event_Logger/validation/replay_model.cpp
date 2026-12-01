// Host runner for the exact header compiled by Arduino. Input is one sample per line.
#include "EEGDetector.h"
#include <cstdio>
#include <cstdlib>

int main(int argc, char **argv) {
  const unsigned blockBegin = argc == 3 ? std::strtoul(argv[1], nullptr, 10) : 0;
  const unsigned blockEnd = argc == 3 ? std::strtoul(argv[2], nullptr, 10) : 0;
  EegDetector detector;
  char line[100];
  unsigned index = 0;
  puts("sample,valid,score,active,trigger");
  while (fgets(line, sizeof(line), stdin)) {
    const float sample = strtof(line, nullptr);
    ++index;
    const EegDecision d = detector.push(sample, index >= blockBegin && index < blockEnd);
    if (d.ready) printf("%u,%u,%.9g,%u,%u\n", index, d.valid, d.score, d.active, d.rising);
  }
}
