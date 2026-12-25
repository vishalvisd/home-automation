// The appliance: four switched outputs, four wall switches and a room
// microphone on one board (docs/appliance-board.md).
//
// It is the room microphone firmware (firmware/mic_module) with the switching
// added, kept as its own sketch by the owner's wish. From the microphone
// firmware, taken over as they are: joining WiFi, updates over WiFi
// (ArduinoOTA), the log over WiFi (nc <ip address> 23), the trial of a new
// firmware with the switch back to the previous one, and sending the sound to
// the Pi in three sizes. Those parts are described in mic_module.ino and in
// src/home_automation/services/mic_protocol.py.
//
// What is added here:
//   - Four outputs (HIGH = on). Each pin lights the LED inside a MOC3063,
//     which fires that output's triac.
//   - Four wall switches (each joins its pin to GND when ON).
//   - The owner's rule (docs/decisions.md), for each output and its switch:
//       the wall switch stays true to its position. Moving it to ON switches
//       the output on, never off. Moving it to OFF switches it off, never on.
//       A command sets the output whatever the switch's position is.
//       After a power cut each output takes its switch's position.
//   - The switches work without WiFi and without the Pi. They are also
//     looked at while the module waits for WiFi at start.
//   - The Pi can set an output over the connection this module opened
//     ("out=2" and "set=on"): that is how a voice command arrives. The module
//     tells the Pi how its outputs and switches stand whenever one changes.
//   - When the module starts itself again (WiFi lost for long, an update, the
//     Restart button), the outputs stay as they are: their pins are held
//     through the restart and their state is kept in the memory that
//     survives it. Only a power cut makes them follow the switches afresh.
//   - Typed in the Serial Monitor (115200 baud):  1 on   3 off   all off   ?
//
// Two places differ from the microphone firmware's proven WiFi code, both
// for the outputs: the wait for WiFi at start also looks at the switches,
// and every restart first holds the output pins.
//
// Never have the USB cable in the ESP32 while the board is on the mains: the
// 5 V supply on the board and the USB would both feed the ESP32.
//
// Building and uploading: see firmware/README.md.

#include <WiFi.h>
#include <ArduinoOTA.h>
#include <Preferences.h>
#include <Update.h>
#include <stdarg.h>
#include <errno.h>
#include <lwip/sockets.h>
#include <driver/i2s.h>
#include <driver/gpio.h>

// WIFI_SSID, WIFI_PASS and OTA_PASS. Copy secrets.example.h to secrets.h and
// fill it in. secrets.h is ignored by git and must never be committed.
#include "secrets.h"

// The smaller sound sizes and the picking of one. Plain C++, no Arduino in it.
#include "sound_sizes.h"

// ---- change this text on every upload, so the log proves the new code is running ----
#define FW_VERSION "appliance-2"

// ---- where the sound goes: the Pi. The Pi has these same two values in
//      src/home_automation/config/application.py. Change both together. ----
const IPAddress PI_ADDRESS(192, 168, 1, 31);
#define PI_PORT 3334
#define PI_CONNECT_TIMEOUT_MS 1000          // how long one call to the Pi may take
#define PI_RETRY_MS 5000                    // wait between two calls
#define PI_STALL_MS 5000                    // hang up if nothing got through for this long

// ---- safety check for new firmware ----
#define TRIAL_MAX_STARTS 3                  // a new firmware gets this many starts to prove itself
#define TRIAL_PASS_MS 60000                 // it passes after running this long with WiFi connected
#define TEST_FAULT 0                        // testing only: 0 = normal, 1 = wrong WiFi password, 2 = crash at startup

char HOSTNAME[24] = "esp32-switch";         // becomes esp32-switch-xxxx in setup(), different on every module
#define LOG_PORT 23
#define LED_PIN 2                           // blue LED on the DevKit V1
#define WIFI_DOWN_RESTART_MS 60000          // restart if WiFi is down this long

// ---- microphone ----
#define I2S_SCK 14
#define I2S_WS  15
#define I2S_SD  32
#define SAMPLE_RATE 16000
#define FRAME_SAMPLES 256                   // 256 samples = 16 ms of sound per frame

// ---- frames sent to the Pi (see mic_protocol.py) ----
#define FRAME_HELLO  1
#define FRAME_AUDIO  2
#define FRAME_STATUS 3
#define FRAME_AUDIO_SMALL    4               // a quarter of the size
#define FRAME_AUDIO_SMALLEST 5               // an eighth
#define FRAME_SETTINGS 16                    // from the Pi: which size to send
#define FRAME_COMMAND  17                    // from the Pi: "do=restart"
#define FRAME_OUTPUTS   6                    // to the Pi: how the outputs and switches stand
#define FRAME_OUTPUT   18                    // from the Pi: "out=2" and "set=on"
#define FRAME_HEADER_BYTES 5                // 0xA5 0x5A, kind, length (2 bytes, low byte first)
#define AUDIO_FRAME_BYTES (FRAME_HEADER_BYTES + 4 + FRAME_SAMPLES * 2)

// ---- how the sound is sent ----
// Measured on 6 Dec 2026: with one small packet per 16 ms block (62 a second)
// a module on a weak link (about -70 dBm) overloaded its own WiFi. It answered
// in 360 to 500 ms instead of 9 ms and lost 18 to 70 % of its sound.
// So the blocks are collected and sent together. Eleven blocks are 5731 bytes,
// which is four full WiFi packets and exactly what the ESP32 lets be on the way
// at one time. That makes about 23 packets a second instead of 62, for the same
// sound. And the queue holds sound for a slow moment, so that costs no sound.
// The price: live listening is up to 0.2 s later, and later still on a bad link.
//
// Measured on 7 Dec 2026: that was not enough. Module 2 ran 18 hours and then
// lost 60 to 90 % again; at the full size its link sits at its limit. So the
// sound can also be sent smaller (sound_sizes.h), and the queue is longer:
// 96 KB hold 3 seconds at the full size, 11 at small and 20 at smallest.
#define SEND_BATCH_BYTES (AUDIO_FRAME_BYTES * 11)   // send when this much waits ...
#define SEND_MAX_WAIT_MS 250                         // ... or when something has waited this long
#define TX_CAPACITY (AUDIO_FRAME_BYTES * 184)        // 95864 bytes, taken from free memory at start

// Version text plus compile time. It changes on every build, so every new build
// goes on trial even if FW_VERSION was not changed.
const char* BUILD_ID = FW_VERSION " " __DATE__ " " __TIME__;

WiFiServer logServer(LOG_PORT);
WiFiClient logClient;
Preferences prefs;                          // small settings store that survives restarts and updates
bool onTrial = false;
String lastRollback;                        // build that was rejected last time, if any

WiFiClient piClient;
bool piConnected = false;
bool piTried = false;
bool piFailLogged = false;
unsigned long lastPiTryMs = 0;
unsigned long lastSendMs = 0;               // last time the Pi took some bytes
unsigned long lastSendTryMs = 0;            // last time the queue was handed to WiFi
static uint8_t* txBuf = NULL;               // frames waiting to go to the Pi (made in setupQueue)
static size_t txCapacity = 0;               // how much it holds
static size_t txLen = 0;
uint32_t audioSeq = 0;                      // counts every 16 ms block taken from the mic, sent or not
uint32_t droppedFrames = 0;                 // blocks that could not be sent since start

int micPeak = 0;                            // loudest sample since the last status line (max 32767)
bool twoMics = false;                       // becomes true when a second mic is seen (2CH board)
static int32_t i2sBuf[FRAME_SAMPLES * 2];   // 2 slots per frame, the mic is in the even one
static int16_t pcmBuf[FRAME_SAMPLES];
static int16_t loudBuf[FRAME_SAMPLES];      // the same sound SMALL_GAIN times louder, for the small sizes

SizeTuner tuner;                            // which size to send, and when to change it
RestartJudge restartJudge;                  // when to start again because nothing gets through
PowerJudge powerJudge;                      // full or low sending power
unsigned long healthySince = 0;             // since when the link has kept up

// How many times in a row the module started itself again without it
// helping. Kept in the one piece of memory that survives a restart (not a
// power cut, after which it holds anything, hence the mark).
RTC_NOINIT_ATTR uint32_t keptMark;
RTC_NOINIT_ATTR uint32_t keptRestartsInARow;
#define KEPT_MARK 0x4D494334
AdpcmState coder;                           // where the 4-bit coder stands
HalfRate halfRate;                          // 16000 to 8000 samples a second
static uint8_t rxBuf[69];                   // one frame from the Pi (5 + 63 bytes, and an end mark)
static size_t rxLen = 0;

// ---- the four outputs and the four wall switches ----
#define OUTPUT_COUNT 4
// Output 1 and 2 are the lamp outputs, 3 and 4 the heavy ones.
const int OUTPUT_PINS[OUTPUT_COUNT] = {13, 27, 25, 33};
const int SWITCH_PINS[OUTPUT_COUNT] = {16, 17, 18, 19};
// A switch's contacts bounce for a few milliseconds when it is moved. A new
// position counts only after it has stayed the same for this long.
#define SWITCH_SETTLE_MS 30

bool outputOn[OUTPUT_COUNT];
bool switchIsOn[OUTPUT_COUNT];              // the position that has been accepted
bool lastReading[OUTPUT_COUNT];             // the position seen at the last look
unsigned long readingSince[OUTPUT_COUNT];
bool outputsChanged = false;                // something to tell the Pi

// How the outputs and switches stood, kept in the one piece of memory that
// survives a restart (not a power cut, after which it holds anything, hence
// the mark).
RTC_NOINIT_ATTR uint32_t keptOutputsMark;
RTC_NOINIT_ATTR uint8_t keptOutputs;        // one bit for each output
RTC_NOINIT_ATTR uint8_t keptSwitches;       // one bit for each switch
#define KEPT_OUTPUTS_MARK 0x4F555434

void logLine(const char* fmt, ...);
bool queueText(uint8_t kind, const char* fmt, ...);

bool readSwitch(int i) {
  // The pin is pulled up inside the ESP32, so a closed switch reads LOW.
  return digitalRead(SWITCH_PINS[i]) == LOW;
}

void keepOutputs() {
  uint8_t outputs = 0, switches = 0;
  for (int i = 0; i < OUTPUT_COUNT; i++) {
    if (outputOn[i]) outputs |= (1 << i);
    if (switchIsOn[i]) switches |= (1 << i);
  }
  keptOutputs = outputs;
  keptSwitches = switches;
  keptOutputsMark = KEPT_OUTPUTS_MARK;
}

void setOutput(int i, bool on, const char* why) {
  outputOn[i] = on;
  digitalWrite(OUTPUT_PINS[i], on ? HIGH : LOW);
  keepOutputs();
  outputsChanged = true;
  logLine("output %d %s (%s)", i + 1, on ? "ON" : "OFF", why);
}

// Runs first thing at every start. After a power cut each output takes its
// switch's position. After a restart the outputs come back as they were,
// unless a switch was moved in between: then that switch counts.
void setupOutputs() {
  esp_reset_reason_t reason = esp_reset_reason();
  bool powerCut = (reason == ESP_RST_POWERON || reason == ESP_RST_BROWNOUT || reason == ESP_RST_EXT
                   || keptOutputsMark != KEPT_OUTPUTS_MARK);

  for (int i = 0; i < OUTPUT_COUNT; i++) pinMode(SWITCH_PINS[i], INPUT_PULLUP);
  delay(20);                                // lets the switch pins settle before the first look

  for (int i = 0; i < OUTPUT_COUNT; i++) {
    switchIsOn[i] = readSwitch(i);
    lastReading[i] = switchIsOn[i];
    readingSince[i] = millis();

    bool keptOn = (keptOutputs >> i) & 1;
    bool keptSwitch = (keptSwitches >> i) & 1;
    outputOn[i] = (powerCut || keptSwitch != switchIsOn[i]) ? switchIsOn[i] : keptOn;

    // The level first, then the pin is let go of its hold: no flicker.
    pinMode(OUTPUT_PINS[i], OUTPUT);
    digitalWrite(OUTPUT_PINS[i], outputOn[i] ? HIGH : LOW);
    gpio_hold_dis((gpio_num_t)OUTPUT_PINS[i]);
    digitalWrite(OUTPUT_PINS[i], outputOn[i] ? HIGH : LOW);
  }
  keepOutputs();
  outputsChanged = true;
  Serial.printf("Outputs at start (%s):", powerCut ? "power came on, as the switches stand" : "restart, as they were");
  for (int i = 0; i < OUTPUT_COUNT; i++) Serial.printf(" %d=%s", i + 1, outputOn[i] ? "ON" : "OFF");
  Serial.println();
}

// Before the module starts itself again: the output pins keep their level
// through the restart, so a lamp does not blink.
void holdOutputs() {
  keepOutputs();
  for (int i = 0; i < OUTPUT_COUNT; i++) gpio_hold_en((gpio_num_t)OUTPUT_PINS[i]);
}

void restartNow() {
  holdOutputs();
  ESP.restart();
}

void lookAtSwitches() {
  for (int i = 0; i < OUTPUT_COUNT; i++) {
    bool reading = readSwitch(i);
    if (reading != lastReading[i]) {
      lastReading[i] = reading;
      readingSince[i] = millis();
      continue;
    }
    if (reading == switchIsOn[i]) continue;
    if (millis() - readingSince[i] < SWITCH_SETTLE_MS) continue;

    // The switch was moved. The output takes the switch's new position; it
    // is never simply reversed.
    switchIsOn[i] = reading;
    setOutput(i, reading, reading ? "switch moved to ON" : "switch moved to OFF");
  }
}

// "0110": one character for each output or switch, the first one first.
void onOffText(const bool* values, char* text) {
  for (int i = 0; i < OUTPUT_COUNT; i++) text[i] = values[i] ? '1' : '0';
  text[OUTPUT_COUNT] = 0;
}

// Typed in the Serial Monitor, for trying the board without the Pi.
void lookAtTypedCommand() {
  if (!Serial.available()) return;
  String text = Serial.readStringUntil('\n');
  text.trim();
  text.toLowerCase();
  if (text.length() == 0) return;

  if (text == "?") {
    for (int i = 0; i < OUTPUT_COUNT; i++) {
      Serial.printf("%d: switch is at %s, output is %s\n", i + 1,
                    switchIsOn[i] ? "ON" : "OFF", outputOn[i] ? "ON" : "OFF");
    }
    return;
  }

  int space = text.indexOf(' ');
  String which = space < 0 ? text : text.substring(0, space);
  String what = space < 0 ? "" : text.substring(space + 1);
  what.trim();
  int number = which.toInt();
  bool all = (which == "all");
  if ((what != "on" && what != "off") || (!all && (number < 1 || number > OUTPUT_COUNT))) {
    Serial.println("type:  1 on   3 off   all off   all on   ?");
    return;
  }
  for (int i = 0; i < OUTPUT_COUNT; i++) {
    if (all || i == number - 1) setOutput(i, what == "on", "typed command");
  }
}

// Print one line to USB serial and, if someone is connected, to the WiFi log.
void logLine(const char* fmt, ...) {
  char buf[200];
  va_list args;
  va_start(args, fmt);
  vsnprintf(buf, sizeof(buf), fmt, args);
  va_end(args);
  Serial.println(buf);
  if (logClient && logClient.connected()) logClient.println(buf);
}

// Runs first thing at every start, before anything that could fail.
// Counts the starts of a firmware that has not proven itself yet,
// and switches back to the previous firmware after too many.
void checkTrialAtBoot() {
  prefs.begin("fwsafe", false);
  lastRollback = prefs.getString("rb", "");

  if (prefs.getString("good", "") == BUILD_ID) {
    onTrial = false;                        // this exact build already passed, never roll it back
    return;
  }

  onTrial = true;
  int starts = prefs.getInt("starts", 0);
  if (prefs.getString("trial", "") != BUILD_ID) {   // first start of a new build
    starts = 0;
    prefs.putString("trial", BUILD_ID);
  }
  starts++;
  prefs.putInt("starts", starts);
  Serial.printf("This firmware is on trial: start %d (allowed %d)\n", starts, TRIAL_MAX_STARTS);

  if (starts > TRIAL_MAX_STARTS) {
    if (Update.canRollBack()) {
      Serial.println("Trial failed. Switching back to the previous firmware.");
      prefs.putString("rb", BUILD_ID);
      prefs.putInt("starts", 0);
      prefs.remove("trial");
      Update.rollBack();
      delay(300);
      restartNow();
    } else {
      Serial.println("Trial failed, but there is no previous firmware to go back to. Staying on this one.");
    }
  }
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.setSleep(false);                     // keeps WiFi responsive (matters for updates and sound)
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, TEST_FAULT == 1 ? "wrong-password-for-test" : WIFI_PASS);

  Serial.printf("Connecting to WiFi \"%s\"", WIFI_SSID);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    for (int i = 0; i < 50; i++) {          // half a second, looking at the switches all the while
      lookAtSwitches();
      delay(10);
    }
    Serial.print(".");
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    if (millis() - start > 30000) {
      Serial.println("\nNo WiFi after 30 s. Check the name and password. Restarting.");
      delay(1000);
      restartNow();
    }
  }
  Serial.println();
}

void setupMic() {
  i2s_config_t cfg = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,
    .channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT,   // same setting that worked over USB
    .communication_format = I2S_COMM_FORMAT_STAND_I2S,
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 8,
    .dma_buf_len = FRAME_SAMPLES,
    .use_apll = false,
    .tx_desc_auto_clear = false,
    .fixed_mclk = 0
  };
  i2s_pin_config_t pins = {
    .bck_io_num = I2S_SCK,
    .ws_io_num = I2S_WS,
    .data_out_num = I2S_PIN_NO_CHANGE,
    .data_in_num = I2S_SD
  };
  esp_err_t e1 = i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL);
  esp_err_t e2 = i2s_set_pin(I2S_NUM_0, &pins);
  gpio_pulldown_en((gpio_num_t)I2S_SD);
  logLine("Mic setup: install=%d set_pin=%d (0 means OK)", (int)e1, (int)e2);
}

// ---- talking to the Pi ----

// The queue is too large to be a fixed part of the program, so it is taken
// from free memory once, at the start, before WiFi takes its share. If the
// full size cannot be had, a smaller one is taken; with none at all the
// module sends no sound but still joins WiFi and can be updated.
void setupQueue() {
  static const size_t tries[] = { TX_CAPACITY, AUDIO_FRAME_BYTES * 125, AUDIO_FRAME_BYTES * 62, AUDIO_FRAME_BYTES * 16 };
  for (size_t i = 0; i < sizeof(tries) / sizeof(tries[0]) && txBuf == NULL; i++) {
    txBuf = (uint8_t*)malloc(tries[i]);
    if (txBuf != NULL) txCapacity = tries[i];
  }
  Serial.printf("Sound queue: %u bytes\n", (unsigned)txCapacity);
}

// How full the queue is, 0 to 100.
uint32_t queuePercent() {
  return txCapacity == 0 ? 0 : (uint32_t)(txLen * 100 / txCapacity);
}

// Put one frame in the queue for the Pi. Queues nothing and returns false
// if there is no room. A frame is never queued in part.
bool queueFrame(uint8_t kind, const uint8_t* payload, size_t len) {
  size_t total = FRAME_HEADER_BYTES + len;
  if (txLen + total > txCapacity) return false;
  uint8_t* p = txBuf + txLen;
  p[0] = 0xA5;
  p[1] = 0x5A;
  p[2] = kind;
  p[3] = (uint8_t)(len & 0xFF);
  p[4] = (uint8_t)((len >> 8) & 0xFF);
  memcpy(p + FRAME_HEADER_BYTES, payload, len);
  txLen += total;
  return true;
}

// A frame of text lines "key=value" (the hello and the health).
bool queueText(uint8_t kind, const char* fmt, ...) {
  char buf[240];
  va_list args;
  va_start(args, fmt);
  vsnprintf(buf, sizeof(buf), fmt, args);
  va_end(args);
  return queueFrame(kind, (const uint8_t*)buf, strlen(buf));
}

// The 16 ms of sound in pcmBuf, with its counter in front.
bool queueAudio(uint32_t seq) {
  static uint8_t payload[4 + sizeof(pcmBuf)];
  memcpy(payload, &seq, 4);                 // the ESP32 stores numbers low byte first, as the Pi expects

  if (tuner.size == SIZE_FULL) {
    memcpy(payload + 4, pcmBuf, sizeof(pcmBuf));
    return queueFrame(FRAME_AUDIO, payload, sizeof(payload));
  }

  // The small sizes: after the counter comes where the coder stands (so a
  // lost frame does not spoil the next one), then 4 bits for every sample.
  memcpy(payload + 4, &coder.value, 2);
  payload[6] = coder.index;

  if (tuner.size == SIZE_SMALL) {
    adpcmEncode(loudBuf, FRAME_SAMPLES, payload + 7, coder);
    return queueFrame(FRAME_AUDIO_SMALL, payload, 7 + FRAME_SAMPLES / 2);
  }

  static int16_t half[FRAME_SAMPLES / 2];
  halfRate.process(loudBuf, FRAME_SAMPLES, half);
  adpcmEncode(half, FRAME_SAMPLES / 2, payload + 7, coder);
  return queueFrame(FRAME_AUDIO_SMALLEST, payload, 7 + FRAME_SAMPLES / 4);
}

uint32_t restartsInARow() {
  if (keptMark != KEPT_MARK) { keptMark = KEPT_MARK; keptRestartsInARow = 0; }
  return keptRestartsInARow;
}

// Start the module again, as after a power cut. It joins the WiFi afresh,
// which has cured a connection stuck in a slow state. About 5 to 10 seconds
// of sound are lost, and what waits in the queue.
void restartModule(const char* why) {
  logLine("Restarting: %s", why);
  delay(300);                               // let the line go out
  restartNow();
}

// The Pi's three messages: which size to send ("send=auto" lets the module
// pick), the Restart button of the page ("do=restart"), and an output to set.
void handlePiFrame(uint8_t kind, const char* text) {
  if (kind == FRAME_COMMAND) {
    if (strstr(text, "do=restart") == NULL) return;
    if (onTrial) {                          // a start now would count against the new firmware
      logLine("Pi: restart asked, but this firmware is still on trial; not now");
      return;
    }
    restartModule("asked for in the Pi's page");
    return;
  }

  // "out=2" and "set=on": a voice command, or a button of the page.
  if (kind == FRAME_OUTPUT) {
    const char* out = strstr(text, "out=");
    const char* set = strstr(text, "set=");
    if (out == NULL || set == NULL) return;
    int number = atoi(out + 4);
    bool on = strncmp(set + 4, "on", 2) == 0 && set[6] != 'f';
    bool off = strncmp(set + 4, "off", 3) == 0;
    if (number < 1 || number > OUTPUT_COUNT || (!on && !off)) return;
    setOutput(number - 1, on, "asked by the Pi");
    return;
  }

  if (kind != FRAME_SETTINGS) return;       // from a newer Pi: skipped

  // The setting has up to two lines: "send=" (the sound size) and "power="
  // (the sending power). Either may be missing.
  int send = settingValue(text, "send=", MODE_NAMES, 4);
  if (send >= 0 && tuner.mode != (SendMode)send) {
    tuner.setMode((SendMode)send, millis());
    logLine("Pi: sound size set to %s", MODE_NAMES[send]);
  }

  int power = settingValue(text, "power=", POWER_MODE_NAMES, 3);
  if (power >= 0 && powerJudge.mode != (PowerMode)power) {
    powerJudge.mode = (PowerMode)power;
    logLine("Pi: sending power set to %s", POWER_MODE_NAMES[power]);
    applyPower();
  }
}

// Which of "names" follows "key" in the text, or -1.
int settingValue(const char* text, const char* key, const char* const* names, int count) {
  const char* found = strstr(text, key);
  if (found == NULL) return -1;
  found += strlen(key);

  for (int m = 0; m < count; m++) {
    size_t length = strlen(names[m]);
    char after = found[length];
    if (strncmp(found, names[m], length) == 0 && (after == 0 || after == '\n' || after == '\r')) return m;
  }
  return -1;
}

// Full or low sending power, by the signal and by what the Pi's page asked
// for. Low only with a strong signal; never during a firmware's trial, which
// stays exactly as it was proven. Looked at every 5 seconds, with the signal
// the radio measures anyway.
void applyPower() {
  if (onTrial || WiFi.status() != WL_CONNECTED) return;
  if (!powerJudge.update((int)WiFi.RSSI())) return;

  WiFi.setTxPower(powerJudge.low ? WIFI_POWER_8_5dBm : WIFI_POWER_19_5dBm);
  logLine("Sending power: %s", powerJudge.low ? "low (the signal is strong)" : "full");
}

// Take what the Pi has sent, without ever waiting for it.
void readPi() {
  if (!piConnected) return;

  while (piClient.available() > 0) {
    int b = piClient.read();
    if (b < 0) return;

    rxBuf[rxLen++] = (uint8_t)b;

    // Every frame starts with 0xA5 0x5A; anything else is thrown away.
    if ((rxLen == 1 && rxBuf[0] != 0xA5) || (rxLen == 2 && rxBuf[1] != 0x5A)) { rxLen = 0; continue; }
    if (rxLen < FRAME_HEADER_BYTES) continue;

    size_t length = rxBuf[3] | ((size_t)rxBuf[4] << 8);
    if (length > sizeof(rxBuf) - FRAME_HEADER_BYTES - 1) { rxLen = 0; continue; }   // too long to be ours

    if (rxLen == FRAME_HEADER_BYTES + length) {
      rxBuf[rxLen] = 0;
      handlePiFrame(rxBuf[2], (const char*)rxBuf + FRAME_HEADER_BYTES);
      rxLen = 0;
    }
  }
}

void disconnectPi(const char* why) {
  if (!piConnected) return;
  piClient.stop();
  piConnected = false;
  txLen = 0;                                // never carry half a frame into the next call
  logLine("Pi: disconnected (%s)", why);
}

// Call the Pi if we are not connected. A call that gets no answer takes up to
// PI_CONNECT_TIMEOUT_MS, so it is tried only every PI_RETRY_MS.
void connectPi() {
  if (piConnected || WiFi.status() != WL_CONNECTED) return;
  if (piTried && millis() - lastPiTryMs < PI_RETRY_MS) return;
  piTried = true;
  lastPiTryMs = millis();

  if (!piClient.connect(PI_ADDRESS, PI_PORT, PI_CONNECT_TIMEOUT_MS)) {
    if (!piFailLogged) {
      logLine("Pi: no answer at %s:%d, trying again every %d s",
              PI_ADDRESS.toString().c_str(), PI_PORT, PI_RETRY_MS / 1000);
      piFailLogged = true;
    }
    return;
  }

  // Let the ESP32 fill each WiFi packet before it goes out. (Before 6 Dec 2026
  // this was "true", which sent every small piece at once.)
  piClient.setNoDelay(false);
  txLen = 0;
  piConnected = true;
  piFailLogged = false;
  lastSendMs = millis();
  lastSendTryMs = 0;                         // the hello goes out at once
  rxLen = 0;
  tuner.start(millis());                     // the size stays; how full the old queue was is forgotten

  // The first frame says who this is. "sizes" tells the Pi that this module
  // can send smaller and reads the Pi's setting.
  // "can" tells it what else this module does when the Pi asks.
  queueText(FRAME_HELLO, "name=%s\nversion=%s\nbuild=%s\nrate=%d\nmics=%d\nsizes=full,small,smallest\ncan=restart,power,outputs\noutputs=%d",
            HOSTNAME, FW_VERSION, BUILD_ID, SAMPLE_RATE, twoMics ? 2 : 1, OUTPUT_COUNT);
  outputsChanged = true;                     // the Pi is told how the outputs stand
  healthySince = millis();
  logLine("Pi: connected to %s:%d, sending sound", PI_ADDRESS.toString().c_str(), PI_PORT);
}

// Hand the queue to WiFi without ever waiting. What WiFi cannot take now
// stays in the queue for the next round. Nothing is handed over until enough
// has collected to fill whole packets, or the oldest piece has waited long
// enough; when the link is behind, the queue is long and every round tries.
void sendQueued() {
  if (!piConnected || txLen == 0) return;
  if (txLen < SEND_BATCH_BYTES && millis() - lastSendTryMs < SEND_MAX_WAIT_MS) return;
  lastSendTryMs = millis();

  int sent = send(piClient.fd(), txBuf, txLen, MSG_DONTWAIT);
  if (sent > 0) {
    txLen -= (size_t)sent;
    if (txLen > 0) memmove(txBuf, txBuf + sent, txLen);
    lastSendMs = millis();
  } else if (sent < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
    disconnectPi("could not send");
    return;
  }

  if (millis() - lastSendMs > PI_STALL_MS) disconnectPi("nothing got through for 5 s");
}

// Reads 16 ms of sound from the mic and queues it for the Pi, if connected.
void handleAudio() {
  static float prevIn = 0, prevOut = 0;
  static bool first = true;

  if (piConnected && WiFi.status() != WL_CONNECTED) disconnectPi("WiFi lost");
  if (piConnected && !piClient.connected()) disconnectPi("the Pi closed the connection");

  // Always read the mic, so the level in the status line works without the Pi.
  // The 100 ms limit keeps updates over WiFi working even if the mic is dead.
  size_t bytesRead = 0;
  i2s_read(I2S_NUM_0, i2sBuf, sizeof(i2sBuf), &bytesRead, pdMS_TO_TICKS(100));
  if (bytesRead != sizeof(i2sBuf)) return;

  // Is there a second mic in the other slot? A real mic always shows some noise,
  // an empty slot reads a flat 0. Checked until found, then it stays on.
  if (!twoMics) {
    static int liveFrames = 0;
    int32_t minB = INT32_MAX, maxB = INT32_MIN;
    for (int i = 0; i < FRAME_SAMPLES; i++) {
      int32_t b = i2sBuf[i * 2 + 1] >> 8;
      if (b < minB) minB = b;
      if (b > maxB) maxB = b;
    }
    if (maxB - minB > 64) liveFrames++; else liveFrames = 0;
    if (liveFrames >= 20) {                        // about a third of a second in a row
      twoMics = true;
      logLine("Mic: second mic found, mixing both into one");
    }
  }

  for (int i = 0; i < FRAME_SAMPLES; i++) {
    int32_t s = i2sBuf[i * 2] >> 8;                // 24-bit value from the mic
    if (twoMics) s = (s + (i2sBuf[i * 2 + 1] >> 8)) / 2;   // average of both mics

    // Remove the constant offset (simple high-pass filter, about 13 Hz)
    if (first) { prevIn = (float)s; first = false; }
    float y = (float)s - prevIn + 0.995f * prevOut;
    prevIn = (float)s;
    prevOut = y;

    // 24-bit -> 16-bit, no extra gain here (loudness is added on the Pi side, when listening)
    int32_t v = (int32_t)(y / 256.0f);
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    pcmBuf[i] = (int16_t)v;
    if (abs(v) > micPeak) micPeak = abs(v);

    // The same, SMALL_GAIN times louder, for the small sizes. The Pi makes it
    // that much quieter again, so what is stored has the same loudness.
    int32_t loud = (int32_t)(y / (256.0f / SMALL_GAIN));
    if (loud > 32767) loud = 32767;
    if (loud < -32768) loud = -32768;
    loudBuf[i] = (int16_t)loud;
  }

  // Every block gets the next number, also one that cannot be sent. The jump
  // in the numbers tells the Pi exactly how much sound is missing.
  uint32_t seq = audioSeq++;
  if (piConnected) {
    readPi();

    bool dropped = !queueAudio(seq);               // the queue is full: this block is lost
    if (dropped) droppedFrames++;
    sendQueued();

    // Is the link keeping up? If not, send smaller; if it has been calm for
    // a while, try larger again. (With a size fixed by the Pi, nothing to pick.)
    if (piConnected && tuner.update(millis(), queuePercent(), dropped)) {
      logLine("Sound size: %s (%s)", SIZE_NAMES[tuner.size],
              tuner.mode == MODE_AUTO ? "picked by the module" : "set in the Pi's page");
    }

    // Even the smallest size does not get through, for long: start again.
    // Only when the module picks its own size, and never during a trial.
    bool pressed = dropped || queuePercent() >= SizeTuner::BEHIND_PERCENT;
    if (pressed) healthySince = millis();
    if (restartsInARow() > 0 && millis() - healthySince >= RestartJudge::HEALTHY_MS) {
      keptRestartsInARow = 0;               // the link has kept up for 10 minutes
    }
    if (piConnected && !onTrial
        && restartJudge.update(millis(), tuner.mode == MODE_AUTO, tuner.size, pressed, restartsInARow())) {
      keptRestartsInARow++;
      restartModule("the sound does not get through even at the smallest size");
    }
  }
}

void setupOta() {
  ArduinoOTA.setHostname(HOSTNAME);
  ArduinoOTA.setPassword(OTA_PASS);
  ArduinoOTA.onStart([]() { disconnectPi("update starting"); logLine("OTA: update starting"); });
  ArduinoOTA.onEnd([]()   { logLine("OTA: update received, restarting"); holdOutputs(); });
  ArduinoOTA.onError([](ota_error_t error) { logLine("OTA: error %u, keeping the old firmware", (unsigned)error); });
  ArduinoOTA.begin();
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(50);
  setupOutputs();                           // before anything that waits or could fail
  delay(300);
  pinMode(LED_PIN, OUTPUT);

  // Name this module from its own hardware address, so every module gets a different name
  uint64_t mac = ESP.getEfuseMac();
  snprintf(HOSTNAME, sizeof(HOSTNAME), "esp32-switch-%02x%02x",
           (unsigned)((mac >> 32) & 0xFF), (unsigned)((mac >> 40) & 0xFF));

  Serial.printf("\nBooting, firmware %s\n", BUILD_ID);
  checkTrialAtBoot();
  if (TEST_FAULT == 2) {
    Serial.println("TEST: crashing on purpose");
    delay(200);
    abort();
  }

  setupQueue();                             // the sound queue, before WiFi takes its memory
  connectWifi();
  setupOta();
  logServer.begin();
  digitalWrite(LED_PIN, HIGH);              // LED on = WiFi connected

  logLine("Ready. name=%s build=%s ip=%s", HOSTNAME, BUILD_ID, WiFi.localIP().toString().c_str());
  logLine("Log over WiFi: nc %s %d", WiFi.localIP().toString().c_str(), LOG_PORT);
  setupMic();
}

// Tell the Pi how the outputs and switches stand, when one has changed.
void reportOutputs() {
  if (!outputsChanged || !piConnected) return;
  char outputs[OUTPUT_COUNT + 1], switches[OUTPUT_COUNT + 1];
  onOffText(outputOn, outputs);
  onOffText(switchIsOn, switches);
  if (queueText(FRAME_OUTPUTS, "outputs=%s\nswitches=%s", outputs, switches)) outputsChanged = false;
}

void loop() {
  lookAtSwitches();
  lookAtTypedCommand();
  ArduinoOTA.handle();
  connectPi();
  handleAudio();                            // takes about 16 ms, this paces the loop
  lookAtSwitches();
  reportOutputs();

  // Accept a new log viewer (the newest one replaces the old one)
  WiFiClient incoming = logServer.available();
  if (incoming) {
    if (logClient) logClient.stop();
    logClient = incoming;
    logLine("Log viewer connected. name=%s build=%s", HOSTNAME, BUILD_ID);
    logLine("Trial: %s. Last rejected firmware: %s",
            onTrial ? "ON TRIAL" : "passed",
            lastRollback.length() ? lastRollback.c_str() : "none");
  }

  // Restart if WiFi has been down too long (nobody can press a button inside a wall)
  static unsigned long wifiDownSince = 0;
  if (WiFi.status() == WL_CONNECTED) {
    wifiDownSince = 0;
    digitalWrite(LED_PIN, HIGH);
  } else {
    digitalWrite(LED_PIN, LOW);
    if (wifiDownSince == 0) wifiDownSince = millis();
    if (millis() - wifiDownSince > WIFI_DOWN_RESTART_MS) {
      Serial.println("WiFi down too long. Restarting.");
      delay(200);
      restartNow();
    }
  }

  // A new firmware passes its trial after running long enough with WiFi connected
  if (onTrial && WiFi.status() == WL_CONNECTED && millis() > TRIAL_PASS_MS) {
    prefs.putString("good", BUILD_ID);
    prefs.putInt("starts", 0);
    prefs.remove("trial");
    onTrial = false;
    logLine("Trial passed. This firmware is now saved as the last good one.");
  }

  // Every 5 seconds: one status line for the log, and the health for the Pi
  static unsigned long lastBeat = 0;
  if (millis() - lastBeat >= 5000) {
    lastBeat = millis();
    logLine("name=%s version=%s trial=%s uptime=%lus wifi_signal=%ddBm free_memory=%u pi=%s dropped=%u mics=%d mic_peak=%d",
            HOSTNAME, FW_VERSION, onTrial ? "yes" : "no", millis() / 1000, (int)WiFi.RSSI(), (unsigned)ESP.getFreeHeap(),
            piConnected ? "connected" : "no", (unsigned)droppedFrames, twoMics ? 2 : 1, micPeak);
    applyPower();
    logLine("sound=%s send_mode=%s queue=%u%% restarts=%u power=%s power_mode=%s", SIZE_NAMES[tuner.size],
            MODE_NAMES[tuner.mode], (unsigned)queuePercent(), (unsigned)restartsInARow(),
            powerJudge.low ? "low" : "full", POWER_MODE_NAMES[powerJudge.mode]);
    if (piConnected) {
      queueText(FRAME_STATUS, "uptime=%lu\nwifi_signal=%d\nfree_memory=%u\nmic_peak=%d\nmics=%d\ntrial=%s\ndropped=%u\nsend=%s\nsend_mode=%s\nqueue=%u\nrestarts=%u\npower=%s\npower_mode=%s",
                millis() / 1000, (int)WiFi.RSSI(), (unsigned)ESP.getFreeHeap(),
                micPeak, twoMics ? 2 : 1, onTrial ? "yes" : "no", (unsigned)droppedFrames,
                SIZE_NAMES[tuner.size], MODE_NAMES[tuner.mode], (unsigned)queuePercent(),
                (unsigned)restartsInARow(),
                powerJudge.low ? "low" : "full", POWER_MODE_NAMES[powerJudge.mode]);
    }
    micPeak = 0;
  }
}
