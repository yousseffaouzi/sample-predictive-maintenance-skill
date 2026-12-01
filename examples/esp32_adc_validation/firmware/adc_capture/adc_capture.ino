// Classic ESP32 (ESP32-WROOM-32 / DevKitC), Arduino ESP32 core.
// USB-powered low-voltage fixture only. See README before wiring.
// One raw ADC sample per JSON line. No injected faults in firmware.
#include <Arduino.h>

constexpr uint8_t ADC_PIN = 34;  // ADC1_CH6 on classic ESP32
constexpr uint32_t SAMPLE_PERIOD_MS = 100;
uint32_t sequence = 0;

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  analogSetPinAttenuation(ADC_PIN, ADC_11db);
}

void loop() {
  const uint32_t timestamp = millis();
  const unsigned int code = analogRead(ADC_PIN);
  Serial.printf("{\"schema_version\":1,\"seq\":%lu,\"uptime_ms\":%lu,\"adc_code\":%u}\n",
                static_cast<unsigned long>(sequence),
                static_cast<unsigned long>(timestamp), code);
  ++sequence;
  // Nominal period, not a hardware-timed sampling guarantee.
  delay(SAMPLE_PERIOD_MS);
}
