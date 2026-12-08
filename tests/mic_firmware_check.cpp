// Runs the module firmware's own sound coding and size picking on the Mac,
// for tests/check_mics.py. It includes the very file the firmware is built
// from (firmware/mic_module/sound_sizes.h).
//
//   small     16-bit samples on stdin, in frames of 256. For every frame out:
//             where the coder stood (value 2 bytes, step 1 byte), 128 bytes.
//   smallest  the same after halving the rate: 3 bytes, then 64 bytes.
//   tuner     lines "time_ms queue_percent dropped" or "mode N" on stdin.
//             Out: "time_ms size" for the start and every change of size.
//   restart   lines "time_ms automatic size pressed restarts_before" on stdin.
//             Out: "time_ms" the first time a restart is due.
//   power     lines "mode signal" on stdin (mode 0 auto, 1 full, 2 low).
//             Out: one word a line, "low" or "full": the power after it.

#include "../firmware/mic_module/sound_sizes.h"

#include <cstdio>
#include <cstring>

int main(int argc, char** argv) {
  if (argc < 2) return 2;

  if (strcmp(argv[1], "tuner") == 0) {
    SizeTuner tuner;
    char line[100];
    unsigned long now = 0;

    printf("0 %s\n", SIZE_NAMES[tuner.size]);

    while (fgets(line, sizeof(line), stdin) != NULL) {
      unsigned mode = 0, percent = 0, dropped = 0;

      if (sscanf(line, "mode %u", &mode) == 1) {
        tuner.setMode((SendMode)mode, (uint32_t)now);
        // The firmware asks the tuner again with the next block of sound.
        if (tuner.update((uint32_t)now, 0, false)) printf("%lu %s\n", now, SIZE_NAMES[tuner.size]);
        continue;
      }

      if (sscanf(line, "%lu %u %u", &now, &percent, &dropped) != 3) continue;

      if (tuner.update((uint32_t)now, percent, dropped != 0)) {
        printf("%lu %s\n", now, SIZE_NAMES[tuner.size]);
      }
    }

    return 0;
  }

  if (strcmp(argv[1], "power") == 0) {
    PowerJudge judge;
    char line[100];
    unsigned mode = 0;
    int signal = 0;

    while (fgets(line, sizeof(line), stdin) != NULL) {
      if (sscanf(line, "%u %d", &mode, &signal) != 2) continue;
      judge.mode = (PowerMode)mode;
      judge.update(signal);
      printf("%s\n", judge.low ? "low" : "full");
    }

    return 0;
  }

  if (strcmp(argv[1], "restart") == 0) {
    RestartJudge judge;
    char line[100];
    unsigned long now = 0;
    unsigned automatic = 0, size = 0, pressed = 0, before = 0;

    while (fgets(line, sizeof(line), stdin) != NULL) {
      if (sscanf(line, "%lu %u %u %u %u", &now, &automatic, &size, &pressed, &before) != 5) continue;

      if (judge.update((uint32_t)now, automatic != 0, (SoundSize)size, pressed != 0, before)) {
        printf("%lu\n", now);
        return 0;
      }
    }

    return 0;
  }

  bool smallest = strcmp(argv[1], "smallest") == 0;
  AdpcmState coder;
  HalfRate halfRate;
  int16_t frame[256];
  int16_t half[128];
  uint8_t coded[128];

  while (fread(frame, sizeof(int16_t), 256, stdin) == 256) {
    fwrite(&coder.value, 2, 1, stdout);
    fwrite(&coder.index, 1, 1, stdout);

    if (smallest) {
      halfRate.process(frame, 256, half);
      adpcmEncode(half, 128, coded, coder);
      fwrite(coded, 1, 64, stdout);
    } else {
      adpcmEncode(frame, 256, coded, coder);
      fwrite(coded, 1, 128, stdout);
    }
  }

  return 0;
}
