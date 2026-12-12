// stepper_controller.ino — FlatSat motor controller (Arduino Nano)
// ==================================================================
// Stationary-side controller for the NEMA 17 + A4988 driver.
// Receives simple text commands over USB serial and drives the
// stepper at a continuous, variable rotation rate.
//
// This board does NOT spin — it sits on the fixed base and drives
// the platform via the motor shaft. Connected directly to the
// laptop via USB (no radio needed).
//
// Required library (install via Arduino Library Manager):
//   - AccelStepper (by Mike McCauley)
//
// Wiring (A4988 → Nano):
//   STEP  → D2
//   DIR   → D3
//   ENABLE→ D4   (LOW = enabled, HIGH = disabled/free-spin)
//   GND   → GND
//   VMOT  → 12V supply (separate from Nano logic power!)
//   GND (motor side) → 12V supply GND
//   100µF capacitor across VMOT and motor-side GND
//
// NEMA 17 coils → A4988 1A/1B/2A/2B (per A4988 datasheet)
//
// Serial protocol (115200 baud, newline-terminated commands):
//   SPIN <deg_per_sec>   — start/update continuous spin
//                          positive = CW, negative = CCW
//                          e.g. "SPIN 30" or "SPIN -15.5"
//   STOP                 — decelerate to a stop
//   STATUS               — report current speed and state
//
// Responses (newline-terminated):
//   OK SPIN <deg_per_sec>
//   OK STOP
//   STATUS <deg_per_sec> <running|stopped>
//   ERR <message>

#include <AccelStepper.h>

// ── pin definitions ──────────────────────────────────────────────────────────
#define PIN_STEP    2
#define PIN_DIR     3
#define PIN_ENABLE  4

// ── motor parameters ──────────────────────────────────────────────────────────
// NEMA 17 (17HS4401 / similar): 1.8° per full step = 200 steps/rev
// A4988 configured for 1/16 microstepping (set via MS1/MS2/MS3 jumpers,
// all HIGH = 1/16 step) → 3200 microsteps/rev
#define STEPS_PER_REV       200
#define MICROSTEP_DIVISOR   16
#define MICROSTEPS_PER_REV  (STEPS_PER_REV * MICROSTEP_DIVISOR)   // 3200

#define MAX_SPEED_STEPS_S   4000.0f   // safety cap — steps/sec (~1.25 rev/s)
#define ACCEL_STEPS_S2      2000.0f   // acceleration — steps/sec^2

// ── stepper object ──────────────────────────────────────────────────────────
AccelStepper stepper(AccelStepper::DRIVER, PIN_STEP, PIN_DIR);

// ── state ──────────────────────────────────────────────────────────────────
static float _current_deg_s = 0.0f;
static bool  _running       = false;

// ── command buffer ─────────────────────────────────────────────────────────
static char  _cmdbuf[32];
static uint8_t _cmdlen = 0;

// ── helpers ────────────────────────────────────────────────────────────────

// Convert deg/s to steps/s using microstep resolution
float degPerSecToStepsPerSec(float deg_s) {
    return deg_s * (MICROSTEPS_PER_REV / 360.0f);
}

// Apply a new continuous spin rate (deg/s, signed for direction)
void applySpin(float deg_s) {
    float steps_s = degPerSecToStepsPerSec(deg_s);

    // Clamp to safety limit
    if (steps_s >  MAX_SPEED_STEPS_S) steps_s =  MAX_SPEED_STEPS_S;
    if (steps_s < -MAX_SPEED_STEPS_S) steps_s = -MAX_SPEED_STEPS_S;

    if (fabs(steps_s) < 1e-3f) {
        // Effectively zero — stop
        stepper.setSpeed(0);
        _running = false;
        digitalWrite(PIN_ENABLE, HIGH);  // disable driver (free-spin / save power)
    } else {
        digitalWrite(PIN_ENABLE, LOW);   // enable driver
        stepper.setSpeed(steps_s);
        _running = true;
    }

    _current_deg_s = deg_s;
}

// Process one complete command line
void handleCommand(char* cmd) {
    // Trim trailing whitespace/CR
    int len = strlen(cmd);
    while (len > 0 && (cmd[len-1] == '\r' || cmd[len-1] == '\n' || cmd[len-1] == ' ')) {
        cmd[--len] = '\0';
    }
    if (len == 0) return;

    if (strncmp(cmd, "SPIN", 4) == 0) {
        float deg_s = atof(cmd + 4);
        applySpin(deg_s);
        Serial.print(F("OK SPIN "));
        Serial.println(_current_deg_s, 3);
    }
    else if (strncmp(cmd, "STOP", 4) == 0) {
        applySpin(0.0f);
        Serial.println(F("OK STOP"));
    }
    else if (strncmp(cmd, "STATUS", 6) == 0) {
        Serial.print(F("STATUS "));
        Serial.print(_current_deg_s, 3);
        Serial.print(F(" "));
        Serial.println(_running ? F("running") : F("stopped"));
    }
    else {
        Serial.print(F("ERR unknown command: "));
        Serial.println(cmd);
    }
}

// ── setup ──────────────────────────────────────────────────────────────────
void setup() {
    Serial.begin(115200);
    while (!Serial) { ; }

    pinMode(PIN_ENABLE, OUTPUT);
    digitalWrite(PIN_ENABLE, HIGH);  // start disabled

    stepper.setMaxSpeed(MAX_SPEED_STEPS_S);
    stepper.setAcceleration(ACCEL_STEPS_S2);
    stepper.setSpeed(0);

    Serial.println(F("=== FlatSat Stepper Controller ==="));
    Serial.print(F("Microsteps/rev: "));
    Serial.println(MICROSTEPS_PER_REV);
    Serial.print(F("Max speed: "));
    Serial.print(MAX_SPEED_STEPS_S / (MICROSTEPS_PER_REV / 360.0f), 1);
    Serial.println(F(" deg/s"));
    Serial.println(F("Ready. Commands: SPIN <deg/s>, STOP, STATUS"));
}

// ── loop ──────────────────────────────────────────────────────────────────
void loop() {
    // Read incoming serial commands
    while (Serial.available() > 0) {
        char c = Serial.read();
        if (c == '\n') {
            _cmdbuf[_cmdlen] = '\0';
            handleCommand(_cmdbuf);
            _cmdlen = 0;
        } else if (_cmdlen < sizeof(_cmdbuf) - 1) {
            _cmdbuf[_cmdlen++] = c;
        }
        // else: silently drop overflow chars
    }

    // Drive the stepper continuously (runSpeed() steps at the rate set
    // by setSpeed(), respecting acceleration limits via runSpeedToPosition
    // is NOT used here — runSpeed() gives true continuous rotation)
    if (_running) {
        stepper.runSpeed();
    }
}
