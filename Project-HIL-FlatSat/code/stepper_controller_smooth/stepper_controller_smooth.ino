// stepper_controller.ino — FlatSat motor controller (Arduino Nano ESP32)
// ==================================================================
// FIXED VERSION: uses AccelStepper's acceleration ramping so the motor
// smoothly ramps up to target speed instead of jumping instantly,
// which was causing stall/vibration at higher commanded speeds.
//
// Stationary-side controller for the NEMA 17 + A4988 driver.
// Receives simple text commands over USB serial and drives the
// stepper at a continuous, variable rotation rate.
//
// Required library: AccelStepper (by Mike McCauley)
//
// Serial protocol (115200 baud, newline-terminated commands):
//   SPIN <deg_per_sec>   — smoothly ramp to and hold this speed
//   STOP                 — smoothly decelerate to a stop
//   STATUS               — report current target speed and state
//
// Responses:
//   OK SPIN <deg_per_sec>
//   OK STOP
//   STATUS <deg_per_sec> <running|stopped>
//   ERR <message>
//
// Diagnostics (for the Arduino Serial Monitor — multi-line output, some are
// blocking for several seconds, so don't send these from Python):
//   HELP      — list commands
//   DIAG      — print this Nano's pin levels, position and settings
//   PINTEST   — hold STEP/DIR/ENABLE HIGH then LOW for 4 s each so you can
//               check the voltage at the A4988 pins with a multimeter
//   TEST      — guided test: DIAG, then HOLD (coils energized), then one
//               revolution forward and back, then a symptom -> fault guide
//   HOLD      — energize the coils for 6 s (try turning the shaft by hand)
//   STEPTEST  — one revolution forward, one back, at 90 deg/s
//
// NOTE: the Nano has no feedback from the driver or motor. These tests
// check the Nano's own outputs and make the motor's behavior easy to read;
// the symptom guide printed by TEST maps what you SEE/FEEL to the fault.

#include <AccelStepper.h>

// ── pin definitions ──────────────────────────────────────────────────────────
#define PIN_STEP    2
#define PIN_DIR     3
#ifndef PIN_ENABLE
#define PIN_ENABLE  4      // ENABLE jumper on D4 (reverted: breadboard contact fixed). All labels follow this number
#endif
#define STR_(x) #x
#define STR(x)  STR_(x)

// ── motor parameters ──────────────────────────────────────────────────────────
#define STEPS_PER_REV       200
#define MICROSTEP_DIVISOR   16
#define MICROSTEPS_PER_REV  (STEPS_PER_REV * MICROSTEP_DIVISOR)   // 3200

#define MAX_SPEED_STEPS_S   4000.0f   // safety cap — steps/sec (~450 deg/s)

// Acceleration — this is the key fix. Too high = motor stalls trying to
// ramp too fast (same problem as jumping straight to target speed).
// Too low = takes a long time to reach target. 800 steps/s^2 gives a
// smooth ~2-3 second ramp to reach higher speeds without losing sync.
#define ACCEL_STEPS_S2      800.0f

// ── stepper object ──────────────────────────────────────────────────────────
AccelStepper stepper(AccelStepper::DRIVER, PIN_STEP, PIN_DIR);

// ── state ──────────────────────────────────────────────────────────────────
static float _target_deg_s = 0.0f;
static bool  _running      = false;

// ── command buffer ─────────────────────────────────────────────────────────
static char  _cmdbuf[32];
static uint8_t _cmdlen = 0;

// ── helpers ────────────────────────────────────────────────────────────────
float degPerSecToStepsPerSec(float deg_s) {
    return deg_s * (MICROSTEPS_PER_REV / 360.0f);
}

// Apply a new continuous spin rate — now uses moveTo() with a huge
// target distance so AccelStepper ramps speed smoothly via run(),
// instead of runSpeed() which jumps straight to target with no ramp.
void applySpin(float deg_s) {
    float steps_s = degPerSecToStepsPerSec(deg_s);

    if (steps_s >  MAX_SPEED_STEPS_S) steps_s =  MAX_SPEED_STEPS_S;
    if (steps_s < -MAX_SPEED_STEPS_S) steps_s = -MAX_SPEED_STEPS_S;

    if (fabs(steps_s) < 1e-3f) {
        // Ramp down to a stop smoothly, then fully disable the driver
        // so no holding current flows through the coils (eliminates
        // the audible whine/hum and stops any residual heat generation).
        stepper.moveTo(stepper.currentPosition());
        stepper.runToPosition();          // block briefly until fully stopped
        digitalWrite(PIN_ENABLE, HIGH);   // disable driver — true full stop
        _running = false;
    } else {
        digitalWrite(PIN_ENABLE, LOW);   // enable driver
        stepper.setMaxSpeed(fabs(steps_s));
        // Move toward a far-away target in the correct direction so the
        // motor ramps up to setMaxSpeed and holds it — this is what gives
        // continuous rotation WITH acceleration, unlike runSpeed().
        long target = (steps_s > 0) ? 2000000000L : -2000000000L;
        stepper.moveTo(target);
        _running = true;
    }

    _target_deg_s = deg_s;
}

// ── diagnostics ────────────────────────────────────────────────────────────
static const char* lvl(int v) { return v ? "HIGH" : "LOW"; }

static void stopMotorForTest() {
    if (_running) applySpin(0.0f);
    digitalWrite(PIN_ENABLE, HIGH);   // known state: driver disabled
}

void cmdDiag() {
    Serial.println(F("--- DIAG (Nano side only: cannot see the driver or motor) ---"));
    Serial.print("STEP   (D2) output: ");  Serial.println(lvl(digitalRead(PIN_STEP)));
    Serial.print("DIR    (D3) output: ");  Serial.println(lvl(digitalRead(PIN_DIR)));
    Serial.print("ENABLE (D" STR(PIN_ENABLE) ") output: ");  Serial.print(lvl(digitalRead(PIN_ENABLE)));
    Serial.println(digitalRead(PIN_ENABLE) ? "  (driver DISABLED)" : "  (driver ENABLED)");
    Serial.print("Running: ");             Serial.println(_running ? "yes" : "no");
    Serial.print("Target: ");              Serial.print(_target_deg_s, 3);
    Serial.println(" deg/s");
    Serial.print("Position: ");            Serial.print(stepper.currentPosition());
    Serial.print(" microsteps (");
    Serial.print(stepper.currentPosition() / (float)MICROSTEPS_PER_REV, 3);
    Serial.println(" rev)");
    Serial.print("Step rate now: ");       Serial.print(stepper.speed(), 1);
    Serial.println(" steps/s");
    Serial.print("Microsteps/rev: ");      Serial.println(MICROSTEPS_PER_REV);
    Serial.print("Max speed cap: ");       Serial.print(MAX_SPEED_STEPS_S, 0);
    Serial.println(" steps/s");
}

void cmdHold(unsigned long ms) {
    stopMotorForTest();
    digitalWrite(PIN_ENABLE, LOW);        // driver on, but no stepping
    delay(ms);
    digitalWrite(PIN_ENABLE, HIGH);
}

static void pinPhase(int pin, const char* name, int level, const char* expect) {
    digitalWrite(pin, level);
    Serial.print(name);  Serial.print(" = ");  Serial.print(lvl(level));
    Serial.print("   -> expect ");  Serial.println(expect);
    delay(4000);
}

void cmdPinTest() {
    stopMotorForTest();
    pinMode(PIN_STEP, OUTPUT);
    pinMode(PIN_DIR, OUTPUT);
    digitalWrite(PIN_STEP, LOW);
    digitalWrite(PIN_DIR, LOW);
    Serial.println(F("--- PINTEST (24 s) ---"));
    Serial.println(F("Meter on DC volts: black probe on Nano GND, red probe on the A4988 pin."));
    pinPhase(PIN_STEP,   "STEP   (D2)", HIGH, "~3.3 V at A4988 STEP");
    pinPhase(PIN_STEP,   "STEP   (D2)", LOW,  "~0 V");
    pinPhase(PIN_DIR,    "DIR    (D3)", HIGH, "~3.3 V at A4988 DIR");
    pinPhase(PIN_DIR,    "DIR    (D3)", LOW,  "~0 V");
    pinPhase(PIN_ENABLE, "ENABLE (D" STR(PIN_ENABLE) ")", LOW,  "~0 V at A4988 ENABLE (driver ON, shaft goes firm)");
    pinPhase(PIN_ENABLE, "ENABLE (D" STR(PIN_ENABLE) ")", HIGH, "~3.3 V (driver OFF, shaft free)");
    Serial.println(F("If a pin is right at the Nano but wrong at the A4988, the fault is the"));
    Serial.println(F("wire or breadboard row between them. Right at both = signal side is fine."));
    Serial.println(F("PINTEST done."));
}

void cmdStepTest() {
    stopMotorForTest();
    stepper.setCurrentPosition(0);
    stepper.setMaxSpeed(800.0f);                       // 90 deg/s
    digitalWrite(PIN_ENABLE, LOW);
    delay(500);
    Serial.println(F("FORWARD one revolution (3200 microsteps)..."));
    stepper.moveTo(MICROSTEPS_PER_REV);
    stepper.runToPosition();
    delay(1000);
    Serial.println(F("BACK one revolution..."));
    stepper.moveTo(0);
    stepper.runToPosition();
    digitalWrite(PIN_ENABLE, HIGH);
    Serial.print("Steps commanded: ");  Serial.println(2L * MICROSTEPS_PER_REV);
    Serial.println(F("STEPTEST done."));
}

void cmdTest() {
    Serial.println(F("=== GUIDED TEST (12 V must be connected; mark the shaft with tape) ==="));
    cmdDiag();

    Serial.println(F("[1/2] HOLD for 6 s: coils energized. Try turning the shaft by hand NOW."));
    cmdHold(6000);
    Serial.println(F("      Released."));

    Serial.println(F("[2/2] One revolution forward, then back. Watch the tape mark."));
    cmdStepTest();

    Serial.println(F("--- WHAT YOU SAW -> WHAT IT MEANS ---"));
    Serial.println(F("HOLD: shaft FREE ........ no hold current: 12 V missing at VMOT, VDD (3.3 V)"));
    Serial.println(F("                          missing, ENABLE stuck at 3.3 V (wrong row?), RESET/SLEEP"));
    Serial.println(F("                          not jumpered, coil wires out, or a dead driver chip."));
    Serial.println(F("                          Meter VMOT, VDD and the ENABLE pin; run PINTEST."));
    Serial.println(F("HOLD: shaft FIRM ........ ENABLE, 12 V, logic power and coil wires are OK."));
    Serial.println(F("MOVE: hum/buzz, no turn . coil pairs wrong (use Black+Blue and Green+Red),"));
    Serial.println(F("                          a loose coil wire, or MS1-MS3 not at 3.3 V."));
    Serial.println(F("MOVE: no sound, no turn . STEP (D2) not reaching the driver: run PINTEST."));
    Serial.println(F("MOVE: grinds/stutters ... current limit (VR1) too low, or a bad coil contact."));
    Serial.println(F("MOVE: turns, wrong way .. swap ONE coil's two wires, or ignore it for spinning."));
    Serial.println(F("MOVE: only one direction  DIR (D3) not reaching the driver: run PINTEST."));
    Serial.println(F("MOVE: not back at mark .. lost steps: raise VR1 current, check load/friction."));
    Serial.println(F("MOVE: smooth, ends on mark = the motor and driver are healthy."));
    Serial.println(F("TEST done."));
}

void handleCommand(char* cmd) {
    int len = strlen(cmd);
    while (len > 0 && (cmd[len-1] == '\r' || cmd[len-1] == '\n' || cmd[len-1] == ' ')) {
        cmd[--len] = '\0';
    }
    if (len == 0) return;

    if (strncmp(cmd, "SPIN", 4) == 0) {
        float deg_s = atof(cmd + 4);
        applySpin(deg_s);
        Serial.print(F("OK SPIN "));
        Serial.println(_target_deg_s, 3);
    }
    else if (strncmp(cmd, "STOP", 4) == 0) {
        applySpin(0.0f);
        Serial.println(F("OK STOP"));
    }
    else if (strncmp(cmd, "STATUS", 6) == 0) {
        Serial.print(F("STATUS "));
        Serial.print(_target_deg_s, 3);
        Serial.print(F(" "));
        Serial.println(_running ? F("running") : F("stopped"));
    }
    else if (strcmp(cmd, "DIAG") == 0)     { cmdDiag(); }
    else if (strcmp(cmd, "PINTEST") == 0)  { cmdPinTest(); }
    else if (strcmp(cmd, "TEST") == 0)     { cmdTest(); }
    else if (strcmp(cmd, "STEPTEST") == 0) { cmdStepTest(); }
    else if (strcmp(cmd, "HOLD") == 0) {
        Serial.println(F("HOLD 6 s: try turning the shaft by hand."));
        cmdHold(6000);
        Serial.println(F("HOLD released."));
    }
    else if (strcmp(cmd, "HELP") == 0) {
        Serial.println(F("Commands: SPIN <deg/s>, STOP, STATUS"));
        Serial.println(F("Diagnostics: DIAG, PINTEST, TEST, HOLD, STEPTEST"));
    }
    else {
        Serial.print(F("ERR unknown command: "));
        Serial.println(cmd);
    }
}

void setup() {
    Serial.begin(115200);
    while (!Serial) { ; }

    pinMode(PIN_ENABLE, OUTPUT);
    digitalWrite(PIN_ENABLE, HIGH);  // start disabled

    stepper.setMaxSpeed(MAX_SPEED_STEPS_S);
    stepper.setAcceleration(ACCEL_STEPS_S2);
    stepper.setCurrentPosition(0);

    Serial.println(F("=== FlatSat Stepper Controller (smooth ramp) ==="));
    Serial.print(F("Microsteps/rev: "));
    Serial.println(MICROSTEPS_PER_REV);
    Serial.print(F("Acceleration: "));
    Serial.print(ACCEL_STEPS_S2);
    Serial.println(F(" steps/s^2"));
    Serial.println(F("Ready. Commands: SPIN <deg/s>, STOP, STATUS"));
    Serial.println(F("Diagnostics: DIAG, PINTEST, TEST, HOLD, STEPTEST (type HELP)"));
}

void loop() {
    while (Serial.available() > 0) {
        char c = Serial.read();
        if (c == '\n') {
            _cmdbuf[_cmdlen] = '\0';
            handleCommand(_cmdbuf);
            _cmdlen = 0;
        } else if (_cmdlen < sizeof(_cmdbuf) - 1) {
            _cmdbuf[_cmdlen++] = c;
        }
    }

    // run() ramps speed according to setAcceleration() until it reaches
    // setMaxSpeed(), then holds that speed toward the target position —
    // this is what gives smooth acceleration instead of instant jumps.
    if (_running) {
        stepper.run();
    }
}
