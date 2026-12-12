// mag_selftest.ino - standalone HMC5883L check (does NOT use the flight firmware).
// Open Serial Monitor at 115200. Plate still. Prints: chip ID, self-test per axis, then 30 plain reads.
#include <Wire.h>
#define MPU 0x68
#define MAG 0x1E

void wr(uint8_t a, uint8_t r, uint8_t v) { Wire.beginTransmission(a); Wire.write(r); Wire.write(v); Wire.endTransmission(); }

bool readXYZ(int16_t &x, int16_t &y, int16_t &z, uint8_t &status) {
  Wire.beginTransmission(MAG); Wire.write(0x03);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((uint8_t)MAG, (uint8_t)6) != 6) return false;
  x = (Wire.read() << 8) | Wire.read();
  z = (Wire.read() << 8) | Wire.read();      // register order is X, Z, Y
  y = (Wire.read() << 8) | Wire.read();
  Wire.beginTransmission(MAG); Wire.write(0x09); Wire.endTransmission(false);
  Wire.requestFrom((uint8_t)MAG, (uint8_t)1); status = Wire.read();
  return true;
}

void setup() {
  Serial.begin(115200); Wire.begin(); Wire.setClock(100000);   // slow bus on purpose
  wr(MPU, 0x6B, 0x00);   // wake MPU-6050
  wr(MPU, 0x6A, 0x00);   // I2C master off
  wr(MPU, 0x37, 0x02);   // bypass on so the Mega can see 0x1E
  delay(100);

  Wire.beginTransmission(MAG); Wire.write(0x0A); Wire.endTransmission(false);
  Wire.requestFrom((uint8_t)MAG, (uint8_t)3);
  char id[4] = {0,0,0,0}; for (int i = 0; i < 3 && Wire.available(); i++) id[i] = Wire.read();
  Serial.print(F("Chip ID (expect H43): ")); Serial.println(id);

  // Positive-bias self test (datasheet): CRA=0x71, CRB=0xA0 (gain 5), single measurement.
  // Every axis should read 243..575 counts.
  wr(MAG, 0x00, 0x71); wr(MAG, 0x01, 0xA0);
  int16_t x, y, z; uint8_t st;
  for (int i = 0; i < 4; i++) { wr(MAG, 0x02, 0x01); delay(100); readXYZ(x, y, z, st); }  // first reads settle
  Serial.print(F("Self-test  X=")); Serial.print(x); Serial.print(F(" Y=")); Serial.print(y);
  Serial.print(F(" Z=")); Serial.println(z);
  Serial.print(F("  X ")); Serial.println((x >= 243 && x <= 575) ? F("PASS") : F("FAIL"));
  Serial.print(F("  Y ")); Serial.println((y >= 243 && y <= 575) ? F("PASS") : F("FAIL"));
  Serial.print(F("  Z ")); Serial.println((z >= 243 && z <= 575) ? F("PASS") : F("FAIL"));

  // Back to normal: 8 avg, 15 Hz, no bias, +/-1.3 Ga, single mode per read.
  wr(MAG, 0x00, 0x70); wr(MAG, 0x01, 0x20);
  Serial.println(F("30 normal reads at 10 Hz (X Y Z status):"));
  for (int i = 0; i < 30; i++) {
    wr(MAG, 0x02, 0x01); delay(100);
    if (readXYZ(x, y, z, st)) { Serial.print(x); Serial.print(' '); Serial.print(y); Serial.print(' '); Serial.print(z); Serial.print(' '); Serial.println(st); }
    else Serial.println(F("read failed"));
  }
  Serial.println(F("done"));
}
void loop() {}
