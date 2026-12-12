// mag_bypass_scan.ino - tells apart: wiring fault / HMC5883L / QMC5883L clone
// Mega: SDA = 20, SCL = 21. Serial Monitor at 115200.
#include <Wire.h>

static int rd(uint8_t addr, uint8_t reg) {
  Wire.beginTransmission(addr); Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom(addr, (uint8_t)1) != 1) return -1;
  return Wire.read();
}
static bool wr(uint8_t addr, uint8_t reg, uint8_t v) {
  Wire.beginTransmission(addr); Wire.write(reg); Wire.write(v);
  return Wire.endTransmission() == 0;
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  delay(500);
  Serial.println(F("=== mag bypass scan ==="));

  int who = rd(0x68, 0x75);
  Serial.print(F("MPU WHO_AM_I @0x68: "));
  if (who < 0) Serial.println(F("NO ANSWER -> wiring / power problem (check SDA=20, SCL=21, VCC_IN=5V, GND, solder joints)"));
  else { Serial.print(F("0x")); Serial.println(who, HEX); }

  wr(0x68, 0x6B, 0x00);  // wake up
  wr(0x68, 0x6A, 0x00);  // I2C master off (required for bypass)
  bool ok = wr(0x68, 0x37, 0x02);  // bypass on
  Serial.print(F("bypass write: ")); Serial.println(ok ? F("ok") : F("FAILED"));
  delay(100);

  Serial.println(F("Scan with bypass on:"));
  int n = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.print(F("  found 0x")); if (a < 16) Serial.print('0'); Serial.print(a, HEX);
      if (a == 0x68) Serial.print(F("  MPU-6050"));
      if (a == 0x77) Serial.print(F("  BMP180/BMP280"));
      if (a == 0x1E) Serial.print(F("  HMC5883L"));
      if (a == 0x0D) Serial.print(F("  QMC5883L (NOT an HMC)"));
      Serial.println(); n++;
    }
  }
  if (!n) Serial.println(F("  nothing found"));

  int a = rd(0x1E, 0x0A), b = rd(0x1E, 0x0B), c = rd(0x1E, 0x0C);
  Serial.print(F("HMC ID @0x1E (expect 0x48 0x34 0x33 = H43): "));
  Serial.print(a, HEX); Serial.print(' '); Serial.print(b, HEX); Serial.print(' '); Serial.println(c, HEX);
  int q = rd(0x0D, 0x0D);
  Serial.print(F("QMC chip ID @0x0D reg 0x0D (expect 0xFF): "));
  Serial.println(q, HEX);
  Serial.println(F("done"));
}
void loop() {}
