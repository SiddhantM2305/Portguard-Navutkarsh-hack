
#include <DHT.h>
#include <ArduinoJson.h>

// ---------------- PIN CONFIGURATION ----------------

#define MQ2_PIN          34
#define MQ135_PIN        35

#define DHT_PIN          4
#define DHT_TYPE         DHT11

#define EMERGENCY_PIN    27

// UART2
#define ESP1_RX          16
#define ESP1_TX          17

// ---------------- OBJECTS ----------------

DHT dht(DHT_PIN, DHT_TYPE);

HardwareSerial ESP1(2);

// ---------------- CONFIGURATION ----------------

// These are demonstration ADC thresholds only.
// Calibrate using the actual sensors and environment.
const int MQ2_THRESHOLD = 2000;
const int MQ135_THRESHOLD = 2000;

// ---------------- VARIABLES ----------------

unsigned long lastSensorRead = 0;
unsigned long eventCounter = 1;

bool previousEmergencyState = false;

// ---------------- SEND SAFETY DATA ----------------

void sendSafetyData() {

  int mq2Value = analogRead(MQ2_PIN);
  int mq135Value = analogRead(MQ135_PIN);

  float temperature = dht.readTemperature();
  float humidity = dht.readHumidity();

  bool emergencyPressed =
    (digitalRead(EMERGENCY_PIN) == LOW);

  bool gasAlert =
    (mq2Value > MQ2_THRESHOLD ||
     mq135Value > MQ135_THRESHOLD);

  bool alert =
    (gasAlert || emergencyPressed);

  JsonDocument doc;

  doc["event_id"] = String("ESP2-") + eventCounter++;
  doc["timestamp_ms"] = millis();

  doc["device_id"] = "ESP2-SAFETY-CONTROLLER";

  doc["service"] = alert
    ? "safety_alert"
    : "safety_monitoring";

  doc["mq2_adc"] = mq2Value;
  doc["mq135_adc"] = mq135Value;

  if (!isnan(temperature)) {
    doc["temperature_c"] = temperature;
  }

  if (!isnan(humidity)) {
    doc["humidity_pct"] = humidity;
  }

  doc["emergency_button"] = emergencyPressed;

  doc["gas_alert"] = gasAlert;

  doc["status"] = alert ? "alert" : "normal";

  doc["approval"] = "pending";
  doc["source_type"] = "LIVE";

  doc["rate_inr"] = 0;

  // Send to ESP32-1
  serializeJson(doc, ESP1);
  ESP1.println();

  // Local debugging output
  Serial.print("MQ2: ");
  Serial.print(mq2Value);

  Serial.print(" | MQ135: ");
  Serial.print(mq135Value);

  Serial.print(" | Temperature: ");
  Serial.print(temperature);

  Serial.print(" | Humidity: ");
  Serial.print(humidity);

  Serial.print(" | Emergency: ");
  Serial.println(emergencyPressed ? "PRESSED" : "NORMAL");
}

// ---------------- SETUP ----------------

void setup() {

  Serial.begin(115200);

  analogReadResolution(12);

  pinMode(MQ2_PIN, INPUT);
  pinMode(MQ135_PIN, INPUT);

  pinMode(EMERGENCY_PIN, INPUT_PULLUP);

  dht.begin();

  // UART communication with ESP32-1
  ESP1.begin(
    115200,
    SERIAL_8N1,
    ESP1_RX,
    ESP1_TX
  );

  Serial.println("================================");
  Serial.println("PORTGUARD ESP32-2 STARTED");
  Serial.println("SAFETY MONITORING ACTIVE");
  Serial.println("================================");
}

// ---------------- MAIN LOOP ----------------

void loop() {

  if (millis() - lastSensorRead >= 2000) {

    lastSensorRead = millis();

    sendSafetyData();
  }
}
