// Switch trial: one lamp and one wall switch, on a desk.
//
// This is not the room microphone firmware and shares nothing with it.
// It has no WiFi yet: it is for the first, low-voltage step of the trial
// in docs/switch-trial-circuit.md, with the ESP32 on the Mac's USB cable.
//
// What it does:
//   - Reads one wall switch on GPIO 27 (the switch joins the pin to GND).
//   - Switches one lamp on GPIO 26 (HIGH = lamp on). On the breadboard that
//     is an ordinary LED; later it is the MOC3063 that fires the triac.
//   - Takes a typed command from the Serial Monitor (115200 baud), which
//     stands in for the voice command:   on    off    ?
//   - The board's own blue light (GPIO 2) shows the same as the lamp.
//
// The owner's rule (docs/decisions.md):
//   - The wall switch stays true to its position. Moving it to ON switches
//     the lamp on, never off. Moving it to OFF switches the lamp off, never on.
//   - A command sets the lamp whatever the switch's position is.
//   - So after "off" with the switch at ON, the lamp stays off until the
//     switch is moved to OFF and then to ON again.
//   - At start, and so after a power cut, the lamp takes the switch's position.

const int LAMP_PIN = 26;
const int SWITCH_PIN = 27;
const int BOARD_LIGHT_PIN = 2;

// A switch's contacts bounce for a few milliseconds when it is moved. A new
// position counts only after it has stayed the same for this long.
const unsigned long SWITCH_SETTLE_MS = 30;

bool lampOn = false;
bool switchIsOn = false;         // the position that has been accepted
bool lastReading = false;        // the position seen at the last look
unsigned long readingSince = 0;  // when lastReading was first seen

bool readSwitch() {
  // The pin is pulled up inside the ESP32, so a closed switch reads LOW.
  return digitalRead(SWITCH_PIN) == LOW;
}

void setLamp(bool on, const char *why) {
  lampOn = on;
  digitalWrite(LAMP_PIN, on ? HIGH : LOW);
  digitalWrite(BOARD_LIGHT_PIN, on ? HIGH : LOW);
  Serial.printf("lamp %s   (%s)\n", on ? "ON" : "OFF", why);
}

void showState() {
  Serial.printf("switch is at %s, lamp is %s\n",
                switchIsOn ? "ON" : "OFF", lampOn ? "ON" : "OFF");
}

void lookAtSwitch() {
  bool reading = readSwitch();
  if (reading != lastReading) {
    lastReading = reading;
    readingSince = millis();
    return;
  }
  if (reading == switchIsOn) return;
  if (millis() - readingSince < SWITCH_SETTLE_MS) return;

  // The switch was moved. The lamp takes the switch's new position; it is
  // never simply reversed.
  switchIsOn = reading;
  setLamp(switchIsOn, switchIsOn ? "switch moved to ON" : "switch moved to OFF");
}

void lookAtTypedCommand() {
  if (!Serial.available()) return;
  String text = Serial.readStringUntil('\n');
  text.trim();
  text.toLowerCase();
  if (text == "on") {
    setLamp(true, "command");
  } else if (text == "off") {
    setLamp(false, "command");
  } else if (text == "?") {
    showState();
  } else if (text.length() > 0) {
    Serial.println("type:  on   off   ?");
  }
}

void setup() {
  // The lamp pin first, and off, before anything else.
  pinMode(LAMP_PIN, OUTPUT);
  digitalWrite(LAMP_PIN, LOW);
  pinMode(BOARD_LIGHT_PIN, OUTPUT);
  digitalWrite(BOARD_LIGHT_PIN, LOW);
  pinMode(SWITCH_PIN, INPUT_PULLUP);

  Serial.begin(115200);
  Serial.setTimeout(50);
  delay(100);  // lets the switch pin settle before the first look

  switchIsOn = readSwitch();
  lastReading = switchIsOn;
  readingSince = millis();
  Serial.println();
  Serial.println("switch trial 1");
  setLamp(switchIsOn, "start: the lamp takes the switch's position");
  Serial.println("type:  on   off   ?");
}

void loop() {
  lookAtSwitch();
  lookAtTypedCommand();
  delay(2);
}
