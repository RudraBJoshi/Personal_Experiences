// packet.cpp — CRC-32 and packet serializer
// ===========================================

#include "packet.h"

// ── CRC-32 (standard polynomial 0xEDB88320, matches Python zlib.crc32) ─────────
uint32_t crc32(const uint8_t* data, size_t length) {
    uint32_t crc = 0xFFFFFFFF;
    for (size_t i = 0; i < length; i++) {
        crc ^= data[i];
        for (int j = 0; j < 8; j++) {
            crc = (crc >> 1) ^ (0xEDB88320 & -(crc & 1));
        }
    }
    return crc ^ 0xFFFFFFFF;
}

// ── send_packet ────────────────────────────────────────────────────────────────
// Fills magic + timestamp, computes CRC, writes the full 46-byte packet to Serial.
void send_packet(TelemetryPacket* pkt) {
    pkt->magic        = PACKET_MAGIC;
    pkt->timestamp_ms = millis();

    // CRC covers everything except the crc field itself
    size_t payload_size = sizeof(TelemetryPacket) - sizeof(uint32_t);
    pkt->crc = crc32((const uint8_t*)pkt, payload_size);

    Serial.write((const uint8_t*)pkt, sizeof(TelemetryPacket));
}
