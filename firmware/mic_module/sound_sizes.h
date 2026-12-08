// The sound sizes of a room microphone module, and how it picks one.
//
// A weak WiFi link cannot carry the sound at its full size, so the module
// can send it smaller:
//
//   full      16 bits a sample, 16000 samples a second (as it always was)
//   small     4 bits a sample: a quarter of the size, nearly the same sound
//   smallest  4 bits a sample at 8000 samples a second: an eighth, and it
//             sounds like a telephone call
//
// The coding is IMA ADPCM, the same as Python's audioop on the Pi, bit for
// bit. How the frames look is written in
// src/home_automation/services/mic_protocol.py.
//
// This file has no Arduino in it on purpose: tests/check_mics.py compiles
// it on the Mac (tests/mic_firmware_check.cpp) and checks the coding
// against the Pi's and the tuning against made-up WiFi trouble.

#pragma once

#include <stdint.h>
#include <string.h>

enum SoundSize : uint8_t { SIZE_FULL = 0, SIZE_SMALL = 1, SIZE_SMALLEST = 2 };

// What the Pi may tell the module: pick the size yourself, or use this one.
enum SendMode : uint8_t { MODE_AUTO = 0, MODE_FULL = 1, MODE_SMALL = 2, MODE_SMALLEST = 3 };

static const char* const SIZE_NAMES[] = { "full", "small", "smallest" };
static const char* const MODE_NAMES[] = { "auto", "full", "small", "smallest" };

// How much louder the sound is made before it is coded small. The Pi makes
// it this much quieter again (SMALL_GAIN in mic_protocol.py). The sound of
// these microphones is very quiet and the coder is coarse at the bottom.
#define SMALL_GAIN 4

// ---------------------------------------------------------------------------
// 16-bit samples to 4-bit ones (IMA ADPCM)
// ---------------------------------------------------------------------------

struct AdpcmState {
  int16_t value = 0;   // the coder's last value
  uint8_t index = 0;   // its step number, 0 to 88
};

static const int8_t ADPCM_STEP_CHANGE[16] = {
  -1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8
};

static const int16_t ADPCM_STEPS[89] = {
  7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37,
  41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173,
  190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
  724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
  2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894,
  6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289,
  16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767
};

// Codes "count" samples (an even number) into count / 2 bytes. The first
// sample of a byte goes in its upper half. The state carries on from frame
// to frame.
static inline void adpcmEncode(const int16_t* in, int count, uint8_t* out, AdpcmState& state) {
  int32_t value = state.value;
  int index = state.index;
  int step = ADPCM_STEPS[index];
  uint8_t upper = 0;

  for (int i = 0; i < count; i++) {
    int32_t diff = (int32_t)in[i] - value;
    uint8_t code = 0;
    if (diff < 0) { code = 8; diff = -diff; }

    int32_t change = step >> 3;
    if (diff >= step) { code |= 4; diff -= step; change += step; }
    step >>= 1;
    if (diff >= step) { code |= 2; diff -= step; change += step; }
    step >>= 1;
    if (diff >= step) { code |= 1; change += step; }

    if (code & 8) value -= change; else value += change;
    if (value > 32767) value = 32767;
    if (value < -32768) value = -32768;

    index += ADPCM_STEP_CHANGE[code];
    if (index < 0) index = 0;
    if (index > 88) index = 88;
    step = ADPCM_STEPS[index];

    if (i & 1) out[i >> 1] = (uint8_t)(upper | code);
    else upper = (uint8_t)(code << 4);
  }

  state.value = (int16_t)value;
  state.index = (uint8_t)index;
}

// ---------------------------------------------------------------------------
// 16000 samples a second to 8000
// ---------------------------------------------------------------------------

// Every second sample is kept, after a filter that takes away what 8000
// samples a second cannot hold (above about 4000 Hz). Without the filter
// those high sounds would come back as false low ones.
class HalfRate {
 public:
  // "count" samples in (an even number, at most 256), count / 2 out.
  void process(const int16_t* in, int count, int16_t* out) {
    int16_t line[TAPS - 1 + 256];
    memcpy(line, history, sizeof(history));
    memcpy(line + TAPS - 1, in, (size_t)count * sizeof(int16_t));

    for (int m = 0; m < count / 2; m++) {
      const int16_t* x = line + 2 * m;         // x[0] is the oldest of 15
      int32_t sum = 16384 * (int32_t)x[7]
                  + 9955 * ((int32_t)x[6] + x[8])
                  - 2232 * ((int32_t)x[4] + x[10])
                  + 528 * ((int32_t)x[2] + x[12])
                  - 118 * ((int32_t)x[0] + x[14]);
      sum >>= 15;
      if (sum > 32767) sum = 32767;
      if (sum < -32768) sum = -32768;
      out[m] = (int16_t)sum;
    }

    memcpy(history, line + count, sizeof(history));
  }

 private:
  static const int TAPS = 15;
  int16_t history[TAPS - 1] = { 0 };
};

// ---------------------------------------------------------------------------
// Picking the size
// ---------------------------------------------------------------------------

// The module looks at its own waiting queue. When the queue fills, the WiFi
// link is not carrying the sound, and the next smaller size is taken. After
// a calm stretch the next larger size is tried again. A try that fails makes
// the wait before the next try twice as long, so a link that is simply weak
// is not disturbed every few minutes.
struct SizeTuner {
  static const uint32_t BEHIND_PERCENT = 50;        // the queue this full: falling behind
  static const uint32_t CALM_PERCENT = 25;          // under this: calm
  static const uint32_t BEHIND_MS = 1000;           // behind this long: one size smaller, before the queue is full
  static const uint32_t SETTLE_MS = 15000;          // after going smaller, let the queue empty first
  static const uint32_t FIRST_TRY_MS = 300000;      // calm for 5 minutes: try one size larger
  static const uint32_t LONGEST_TRY_MS = 3600000;   // never wait longer than an hour for a try
  static const uint32_t PROOF_MS = 120000;          // a larger size has to hold for 2 minutes

  SendMode mode = MODE_AUTO;
  SoundSize size = SIZE_FULL;
  uint32_t tryAfterMs = FIRST_TRY_MS;

  bool behind = false;
  uint32_t behindSince = 0;
  uint32_t calmSince = 0;
  uint32_t lastStepMs = 0;
  bool lastStepWasSmaller = false;
  bool onProof = false;                              // a larger size is being tried

  // What the Pi said. Going back to "auto" starts from the size in use.
  void setMode(SendMode wanted, uint32_t now) {
    mode = wanted;
    start(now);
  }

  // A new call to the Pi: forget how full the old queue was.
  void start(uint32_t now) {
    behind = false;
    calmSince = now;
    lastStepMs = now;
    lastStepWasSmaller = false;
    onProof = false;
    tryAfterMs = FIRST_TRY_MS;
  }

  // Called for every block of sound. "queuePercent" is how full the queue
  // is; "dropped" says a block was just lost. True when the size changed.
  bool update(uint32_t now, uint32_t queuePercent, bool dropped) {
    if (mode != MODE_AUTO) {
      SoundSize fixed = (SoundSize)(mode - 1);
      if (size == fixed) return false;
      size = fixed;
      return true;
    }

    bool pressed = dropped || queuePercent >= BEHIND_PERCENT;
    if (pressed && !behind) { behind = true; behindSince = now; }
    if (!pressed) behind = false;
    if (dropped || queuePercent >= CALM_PERCENT) calmSince = now;

    bool settled = !lastStepWasSmaller || now - lastStepMs >= SETTLE_MS;

    if (behind && now - behindSince >= BEHIND_MS && settled && size < SIZE_SMALLEST) {
      if (onProof && now - lastStepMs < PROOF_MS) {
        tryAfterMs = tryAfterMs >= LONGEST_TRY_MS / 2 ? LONGEST_TRY_MS : tryAfterMs * 2;
      }
      size = (SoundSize)(size + 1);
      step(now, true);
      return true;
    }

    if (onProof && now - lastStepMs >= PROOF_MS) {
      onProof = false;                               // the larger size held
      tryAfterMs = FIRST_TRY_MS;
    }

    if (size > SIZE_FULL && now - calmSince >= tryAfterMs && now - lastStepMs >= tryAfterMs) {
      size = (SoundSize)(size - 1);
      step(now, false);
      onProof = true;
      return true;
    }

    return false;
  }

 private:
  void step(uint32_t now, bool smaller) {
    lastStepMs = now;
    lastStepWasSmaller = smaller;
    behind = false;
    calmSince = now;
    onProof = false;
  }
};

// ---------------------------------------------------------------------------
// Starting again when even the smallest size does not get through
// ---------------------------------------------------------------------------

// Seen on 6 and 7 Dec 2026: a module's WiFi connection can drop into a slow
// state it does not leave by itself, at the same signal. Joining the WiFi
// afresh cured it both times (a reflash did that). So when the module picks
// its own size, is at the smallest, and still falls behind for long, it
// starts again. A start that does not help makes the wait before the next
// one twice as long, so a link that is simply too weak does not restart the
// module without end.
struct RestartJudge {
  static const uint32_t FIRST_WAIT_MS = 120000;     // behind for 2 minutes at the smallest size
  static const uint32_t LONGEST_WAIT_MS = 3600000;  // never more often than once an hour in the end
  static const uint32_t FORGIVE_MS = 10000;         // a calm stretch this long ends the count
  static const uint32_t HEALTHY_MS = 600000;        // calm for 10 minutes: earlier restarts are forgotten

  bool bad = false;
  uint32_t badSince = 0;
  uint32_t lastPressed = 0;

  // How long to be behind before starting again, after this many restarts
  // in a row that did not help.
  static uint32_t waitFor(uint32_t restartsBefore) {
    if (restartsBefore >= 5) return LONGEST_WAIT_MS;
    uint32_t wait = FIRST_WAIT_MS << restartsBefore;
    return wait > LONGEST_WAIT_MS ? LONGEST_WAIT_MS : wait;
  }

  // Called for every block of sound. "pressed": the queue is half full or
  // a block was just lost. True when it is time to start again.
  bool update(uint32_t now, bool automatic, SoundSize size, bool pressed, uint32_t restartsBefore) {
    if (!automatic || size != SIZE_SMALLEST) { bad = false; return false; }

    if (pressed) {
      if (!bad) { bad = true; badSince = now; }
      lastPressed = now;
    } else if (bad && now - lastPressed >= FORGIVE_MS) {
      bad = false;
    }

    return bad && now - badSince >= waitFor(restartsBefore);
  }
};

// ---------------------------------------------------------------------------
// How strongly the module sends
// ---------------------------------------------------------------------------

// A module right beside its access point does not need its full sending
// power, and the strong bursts of its own radio can be heard as a buzz in
// the microphone a few centimetres away. So with a very strong signal the
// module sends at low power. A weak link keeps the full power: it needs it.
// After a restart the power is always full, so a module cannot shut itself
// out.
enum PowerMode : uint8_t { POWER_AUTO = 0, POWER_FULL = 1, POWER_LOW = 2 };

static const char* const POWER_MODE_NAMES[] = { "auto", "full", "low" };

struct PowerJudge {
  static const int AUTO_LOW_AT = -40;     // on its own: low from this signal (dBm) up
  static const int AUTO_FULL_AT = -55;    // ... and full again below this
  static const int TOLD_LOW_AT = -55;     // told "low": obeyed from this signal up
  static const int TOLD_FULL_AT = -60;    // ... and full again below this, whatever was told

  PowerMode mode = POWER_AUTO;
  bool low = false;

  // "signal" is what the module hears of its access point, in dBm (-30 is
  // very strong, -75 weak). True when the power has to be changed.
  bool update(int signal) {
    bool wanted = false;

    if (mode == POWER_AUTO) wanted = low ? signal >= AUTO_FULL_AT : signal >= AUTO_LOW_AT;
    if (mode == POWER_LOW) wanted = low ? signal >= TOLD_FULL_AT : signal >= TOLD_LOW_AT;

    if (wanted == low) return false;
    low = wanted;
    return true;
  }
};
