/*
  drowsiness_actions.ino  (L293D motor shield: 2 drive motors + 1 stepper)

  Receives commands from the Raspberry Pi over USB serial:
    - drowsiness status  -> stepper turns 90 degrees when TIRED or DROWSY, back when ALERT,
                            plus LED / buzzer patterns for each state
    - motor commands     -> drives the left/right wheel motors

  The Pi decides the status. If the driver's face disappears while they looked impaired
  (eyes closed, head dropping, already TIRED/DROWSY) the Pi keeps sending DROWSY rather
  than NOFACE, so the alarm here keeps going. NOFACE only arrives when they looked alert.

  Protocol (115200 baud, one message per line):
    ALERT | TIRED | DROWSY | NOFACE | CALIBRATING
    M <left> <right>        wheel speeds -255..255, negative = reverse

  Hardware: L293D motor shield (Adafruit v1 or clone) - 3 chips, two 5-screw blocks.
    M1  left drive motor        M2  right drive motor
    M3 + M4  stepper (4-wire: coil A on M3, coil B on M4;
                      5-wire 28BYJ-48: red common wire in the middle GND screw)
  Library: "Adafruit Motor Shield library" (AFMotor) - the original, not V2.
  Free pins: 2, 13, A0-A5. This sketch uses:
    A0  ACTIVE buzzer (+ to A0, - to GND; the kind that beeps on plain DC)
    A1  green LED, A2 amber LED, A3 red LED (each through a 220-330 ohm resistor)
    Pin 2 is kept free for an acknowledge button.

  Never use tone() with this shield: tone() takes over Timer2, which also generates the
  PWM for M1 and M2 (pins 11 and 3), so the drive motors stop working properly. The
  buzzer must be an active one, switched with digitalWrite() and timed with millis().

  Safety: the Pi resends the motor command every 100 ms. If none arrives for
  DRIVE_TIMEOUT_MS the drive motors stop.

  Stepper position: there's no limit switch, so the sketch remembers the last position
  in EEPROM. The very first time, power up with the stepper in the parallel position.
*/

#include <AFMotor.h>
#include <EEPROM.h>

// Must stay above every function: the Arduino IDE auto-inserts function
// prototypes before the first function, and they use this type.
enum Status { UNKNOWN, ALERT, TIRED, DROWSY, NOFACE, CALIBRATING };

// =================================================================== SETTINGS

// ---- drive motors
const uint8_t LEFT_MOTOR  = 1;     // terminal M1
const uint8_t RIGHT_MOTOR = 2;     // terminal M2
const bool INVERT_LEFT  = false;   // flip if that wheel spins backwards on "forward"
const bool INVERT_RIGHT = false;
const unsigned long DRIVE_TIMEOUT_MS = 500;

// ---- stepper (on M3 + M4)
// Steps for one full turn: 200 for most NEMA / 1.8-degree steppers,
// 2048 for the 28BYJ-48 (the small geared one with a 5-wire plug).
const uint16_t STEPS_PER_REV   = 2048;
const uint16_t TURN_STEPS      = STEPS_PER_REV / 4;  // 90 degrees
const uint8_t  RAISE_DIRECTION = FORWARD;            // BACKWARD to turn the other way
const uint16_t STEPPER_RPM     = 10;                 // 28BYJ-48: keep <= 15
const uint8_t  STEP_STYLE      = DOUBLE;             // DOUBLE = most torque
const bool RELEASE_WHEN_IDLE   = true;   // unpower coils when still (stops heating;
                                         // set false if the load drifts back)
const bool LOWER_WHEN_PI_LOST  = true;   // return to parallel if the Pi stops talking

const unsigned long PI_TIMEOUT_MS = 3000;

// Which status puts the stepper where. NOFACE / CALIBRATING leave it where it is,
// so looking away for a moment doesn't make it flap up and down. (A face lost while
// impaired arrives as DROWSY, so it raises the stepper like any other DROWSY.)
long stepperTargetFor(Status s, long current) {
  switch (s) {
    case TIRED:
    case DROWSY: return TURN_STEPS;   // 90 degrees
    case ALERT:  return 0;            // parallel
    default:     return current;
  }
}

// =================================================================== alerts (LEDs + buzzer)
// Everything here is non-blocking: patterns are timed with millis(), never delay(),
// so the motors, stepper and serial keep running.

const uint8_t BUZZER_PIN = A0;   // active buzzer only - see the tone() note at the top
const uint8_t LED_GREEN  = A1;
const uint8_t LED_AMBER  = A2;
const uint8_t LED_RED    = A3;

const unsigned long TIRED_REMIND_MS   = 10000;  // short beep every 10 s while TIRED
const unsigned int  DROWSY_BEEP_MS    = 250;    // DROWSY: 250 ms on / 250 ms off, nonstop
const unsigned long FAULT_CHIRP_MS    = 5000;   // Pi lost: chirp every 5 s
const unsigned int  BLINK_SLOW_MS     = 500;
const unsigned int  BLINK_FAST_MS     = 150;

// ---- buzzer pattern player: `count` beeps (0 = until stopped), onMs on, offMs off
uint8_t buzzLeft = 0;
bool buzzForever = false, buzzOn = false;
unsigned int buzzOnMs = 0, buzzOffMs = 0;
unsigned long buzzAt = 0;

void buzz(uint8_t count, unsigned int onMs, unsigned int offMs) {
  buzzForever = (count == 0);
  buzzLeft = count;
  buzzOnMs = onMs;
  buzzOffMs = offMs;
  buzzOn = true;
  buzzAt = millis();
  digitalWrite(BUZZER_PIN, HIGH);
}

void buzzStop() {
  buzzForever = false;
  buzzLeft = 0;
  buzzOn = false;
  digitalWrite(BUZZER_PIN, LOW);
}

void buzzerUpdate() {
  if (!buzzForever && buzzLeft == 0) return;
  unsigned long now = millis();
  if (buzzOn && now - buzzAt >= buzzOnMs) {
    buzzOn = false;
    buzzAt = now;
    digitalWrite(BUZZER_PIN, LOW);
    if (!buzzForever && --buzzLeft == 0) return;
  } else if (!buzzOn && now - buzzAt >= buzzOffMs) {
    buzzOn = true;
    buzzAt = now;
    digitalWrite(BUZZER_PIN, HIGH);
  }
}

void leds(bool green, bool amber, bool red) {
  digitalWrite(LED_GREEN, green);
  digitalWrite(LED_AMBER, amber);
  digitalWrite(LED_RED, red);
}

bool blinkPhase(unsigned int periodMs) { return (millis() / periodMs) % 2 == 0; }

unsigned long lastReminderAt = 0;
bool everHeardPi = false;

void setupAlerts() {
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_AMBER, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  buzzStop();
  leds(false, false, false);
}

// Enter*: runs once when the state starts.  While*: runs every loop() while in it.
void onEnterAlert()       { buzzStop(); leds(true, false, false); }
void onEnterTired()       { buzzStop(); leds(false, true, false); buzz(1, 150, 0);
                            lastReminderAt = millis(); }
void whileTired() {
  if (millis() - lastReminderAt >= TIRED_REMIND_MS) {
    lastReminderAt = millis();
    buzz(1, 100, 0);
  }
}
void onEnterDrowsy()      { leds(false, false, true); buzz(0, DROWSY_BEEP_MS, DROWSY_BEEP_MS); }
void whileDrowsy()        { /* buzzer pattern runs by itself; flash the red LED with it */
                            digitalWrite(LED_RED, blinkPhase(DROWSY_BEEP_MS)); }
void onEnterNoFace()      { buzzStop(); leds(false, false, false); }
void whileNoFace()        { digitalWrite(LED_AMBER, blinkPhase(BLINK_SLOW_MS)); }  // silent
void onEnterCalibrating() { buzzStop(); leds(false, false, false); }
void whileCalibrating()   { digitalWrite(LED_GREEN, blinkPhase(BLINK_SLOW_MS)); }

// No status from the Pi. Before it has ever talked (still booting) just blink quietly;
// after it went silent, show a fault and chirp - never fall back to silence.
void onPiLost()           { leds(false, false, false); buzz(2, 80, 80); lastReminderAt = millis(); }
void whilePiLost() {
  bool on = blinkPhase(everHeardPi ? BLINK_FAST_MS : BLINK_SLOW_MS);
  if (everHeardPi) {
    digitalWrite(LED_RED, on);
    digitalWrite(LED_AMBER, !on);
    if (millis() - lastReminderAt >= FAULT_CHIRP_MS) {
      lastReminderAt = millis();
      buzz(2, 80, 80);
    }
  } else {
    digitalWrite(LED_AMBER, on);
  }
}

// =================================================================== drive motors

AF_DCMotor leftMotor(LEFT_MOTOR);
AF_DCMotor rightMotor(RIGHT_MOTOR);
unsigned long lastDriveAt = 0;
bool motorsRunning = false;

void driveMotor(AF_DCMotor &m, int speed) {
  m.setSpeed(abs(speed));
  if (speed > 0)      m.run(FORWARD);
  else if (speed < 0) m.run(BACKWARD);
  else                m.run(RELEASE);
}

void setMotors(int left, int right) {
  left  = constrain(left,  -255, 255);
  right = constrain(right, -255, 255);
  driveMotor(leftMotor,  INVERT_LEFT  ? -left  : left);
  driveMotor(rightMotor, INVERT_RIGHT ? -right : right);
  motorsRunning = (left != 0 || right != 0);
}

// =================================================================== stepper
// Moves one step per loop() pass, so driving and serial keep working while it turns.

AF_Stepper stepper(STEPS_PER_REV, 2);   // port 2 = M3 + M4
const unsigned long STEP_INTERVAL_US = 60000000UL / ((unsigned long)STEPS_PER_REV * STEPPER_RPM);

const int  EEPROM_ADDR  = 0;
const byte EEPROM_MAGIC = 0xA7;
long stepperPos = 0;       // steps away from parallel, 0..TURN_STEPS
long stepperTarget = 0;
bool stepperMoving = false;
unsigned long lastStepAt = 0;

void stepperBegin() {
  if (EEPROM.read(EEPROM_ADDR) == EEPROM_MAGIC) {
    EEPROM.get(EEPROM_ADDR + 1, stepperPos);
    if (stepperPos < 0 || stepperPos > (long)TURN_STEPS) stepperPos = 0;
  }
  stepperTarget = stepperPos;
}

void stepperSavePosition() {
  EEPROM.update(EEPROM_ADDR, EEPROM_MAGIC);
  EEPROM.put(EEPROM_ADDR + 1, stepperPos);  // put() only rewrites bytes that changed
}

void stepperUpdate() {
  if (stepperPos == stepperTarget) {
    if (stepperMoving) {
      stepperMoving = false;
      if (RELEASE_WHEN_IDLE) stepper.release();
      stepperSavePosition();
      Serial.println(stepperPos == 0 ? F("stepper parallel") : F("stepper 90"));
    }
    return;
  }
  unsigned long now = micros();
  if (stepperMoving && now - lastStepAt < STEP_INTERVAL_US) return;
  lastStepAt = now;
  stepperMoving = true;

  bool raising = stepperTarget > stepperPos;
  uint8_t lowerDirection = (RAISE_DIRECTION == FORWARD) ? BACKWARD : FORWARD;
  stepper.onestep(raising ? RAISE_DIRECTION : lowerDirection, STEP_STYLE);
  stepperPos += raising ? 1 : -1;
}

// =================================================================== status

Status current = UNKNOWN;
unsigned long lastStatusAt = 0;
bool piLost = true;

Status parseStatus(const char *s) {
  if (strcmp(s, "ALERT") == 0)       return ALERT;
  if (strcmp(s, "TIRED") == 0)       return TIRED;
  if (strcmp(s, "DROWSY") == 0)      return DROWSY;
  if (strcmp(s, "NOFACE") == 0)      return NOFACE;
  if (strcmp(s, "CALIBRATING") == 0) return CALIBRATING;
  return UNKNOWN;
}

void enterState(Status s) {
  current = s;
  stepperTarget = stepperTargetFor(s, stepperTarget);
  switch (s) {
    case ALERT:       onEnterAlert();       Serial.println(F("ack ALERT"));       break;
    case TIRED:       onEnterTired();       Serial.println(F("ack TIRED"));       break;
    case DROWSY:      onEnterDrowsy();      Serial.println(F("ack DROWSY"));      break;
    case NOFACE:      onEnterNoFace();      Serial.println(F("ack NOFACE"));      break;
    case CALIBRATING: onEnterCalibrating(); Serial.println(F("ack CALIBRATING")); break;
    default: break;
  }
}

// =================================================================== serial input

char lineBuf[24];
byte lineLen = 0;

void handleLine(const char *line) {
  if (line[0] == 'M' && line[1] == ' ') {
    int left, right;
    if (sscanf(line + 2, "%d %d", &left, &right) == 2) {
      setMotors(left, right);
      lastDriveAt = millis();
    }
    return;
  }

  Status s = parseStatus(line);
  if (s == UNKNOWN) return;
  lastStatusAt = millis();
  piLost = false;
  everHeardPi = true;
  if (s != current) enterState(s);
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      lineBuf[lineLen] = '\0';
      lineLen = 0;
      handleLine(lineBuf);
    } else if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    } else {
      lineLen = 0;  // overlong garbage line - drop it
    }
  }
}

// =================================================================== main

void setup() {
  Serial.begin(115200);
  setMotors(0, 0);
  stepperBegin();
  setupAlerts();
}

void loop() {
  readSerial();

  // Drive motor watchdog
  if (motorsRunning && millis() - lastDriveAt > DRIVE_TIMEOUT_MS) {
    setMotors(0, 0);
  }

  // Status heartbeat
  if (!piLost && millis() - lastStatusAt > PI_TIMEOUT_MS) {
    piLost = true;
    current = UNKNOWN;
    if (LOWER_WHEN_PI_LOST) stepperTarget = 0;
    onPiLost();
  }

  stepperUpdate();
  buzzerUpdate();

  if (piLost) {
    whilePiLost();
  } else {
    switch (current) {
      case TIRED:       whileTired();       break;
      case DROWSY:      whileDrowsy();      break;
      case NOFACE:      whileNoFace();      break;
      case CALIBRATING: whileCalibrating(); break;
      default: break;
    }
  }
}
