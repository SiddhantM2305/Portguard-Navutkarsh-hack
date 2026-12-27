
#include <SPI.h>
#include <MFRC522.h>
#include <ESP32Servo.h>
#include "HX711.h"
#include <ArduinoJson.h>

// ---------------- PIN CONFIGURATION ----------------

// RFID readers share SPI bus
#define RFID_CARGO_SS    5
#define RFID_WORKER_SS   21
#define RFID_RST         22

// Servo
#define SERVO_PIN        25

// HX711
#define HX711_DT         26
#define HX711_SCK        27

// Voltage sensor
#define VOLTAGE_PIN      35

// UART2
#define ESP2_RX          16
#define ESP2_TX          17

// ---------------- OBJECTS ----------------

MFRC522 cargoRFID(RFID_CARGO_SS, RFID_RST);
MFRC522 workerRFID(RFID_WORKER_SS, RFID_RST);

Servo gateServo;
HX711 scale;

HardwareSerial ESP2(2);

// ---------------- CONFIGURATION ----------------

// IMPORTANT: Calibrate this value for your load cell.
// Replace with your actual calibration factor.
float CALIBRATION_FACTOR = 1.0;

// Adjust according to your voltage sensor circuit.
// This is NOT a universal sensor calibration value.
float VOLTAGE_SENSOR_RATIO = 1.0;

// Servo positions - adjust for your gate mechanism
const int GATE_CLOSED = 0;
const int GATE_OPEN = 90;

// Threshold for detecting a meaningful weight change
const float WEIGHT_CHANGE_KG = 0.10;

// ---------------- VARIABLES ----------------

String activeParcel = "UNASSIGNED";

String lastCargoUID = "";
String lastWorkerUID = "";

unsigned long lastCargoScan = 0;
unsigned long lastWorkerScan = 0;

unsigned long lastWeightRead = 0;
unsigned long lastVoltageRead = 0;

unsigned long eventCounter = 1;

float previousWeightKg = -999;

// ---------------- EVENT OUTPUT ----------------

void sendEvent(
  const char* service,
  float quantity,
  const char* unit,
  const char* status,
  String parcelID
) {
  JsonDocument doc;

  doc["event_id"] = String("ESP1-") + eventCounter++;
  doc["timestamp_ms"] = millis();

  doc["parcel_id"] = parcelID;
  doc["device_id"] = "ESP1-PORT-CONTROLLER";

  doc["service"] = service;
  doc["quantity"] = quantity;
  doc["unit"] = unit;

  doc["status"] = status;
  doc["approval"] = "pending";
  doc["source_type"] = "LIVE";

  doc["rate_inr"] = 0;

  serializeJson(doc, Serial);
  Serial.println();
}

// ---------------- RFID UID ----------------

String readUID(MFRC522 &reader) {
  String uid = "";

  for (byte i = 0; i < reader.uid.size; i++) {
    if (reader.uid.uidByte[i] < 0x10) {
      uid += "0";
    }

    uid += String(reader.uid.uidByte[i], HEX);
  }

  uid.toUpperCase();

  return uid;
}

// ---------------- CARGO RFID ----------------

void checkCargoRFID() {

  if (!cargoRFID.PICC_IsNewCardPresent()) {
    return;
  }

  if (!cargoRFID.PICC_ReadCardSerial()) {
    return;
  }

  String uid = readUID(cargoRFID);

  if (uid != lastCargoUID || millis() - lastCargoScan > 3000) {

    lastCargoUID = uid;
    lastCargoScan = millis();

    activeParcel = uid;

    Serial.println("CARGO RFID DETECTED");

    // Gate pass event
    sendEvent(
      "gate_pass",
      1,
      "pass",
      "detected",
      activeParcel
    );

    // Demonstration: open gate on every detected cargo card.
    // Add UID authorization before using this on a real gate.
    gateServo.write(GATE_OPEN);

    delay(1500);

    gateServo.write(GATE_CLOSED);
  }

  cargoRFID.PICC_HaltA();
  cargoRFID.PCD_StopCrypto1();
}

// ---------------- WORKER RFID ----------------

void checkWorkerRFID() {

  if (!workerRFID.PICC_IsNewCardPresent()) {
    return;
  }

  if (!workerRFID.PICC_ReadCardSerial()) {
    return;
  }

  String uid = readUID(workerRFID);

  if (uid != lastWorkerUID || millis() - lastWorkerScan > 3000) {

    lastWorkerUID = uid;
    lastWorkerScan = millis();

    Serial.println("WORKER RFID DETECTED");

    sendEvent(
      "yard_cleaning",
      1,
      "worker_checkin",
      "worker_identified",
      "UNASSIGNED"
    );
  }

  workerRFID.PICC_HaltA();
  workerRFID.PCD_StopCrypto1();
}

// ---------------- CARGO TRANSFER / LOAD CELL ----------------

void monitorCargoWeight() {

  if (!scale.is_ready()) {
    return;
  }

  if (millis() - lastWeightRead < 5000) {
    return;
  }

  lastWeightRead = millis();

  // Calibration factor must be configured correctly.
  // This assumes scale.get_units() returns grams.
  float weightGrams = scale.get_units(5);

  float weightKg = weightGrams / 1000.0;

  if (weightKg < 0) {
    weightKg = 0;
  }

  if (previousWeightKg == -999 ||
      abs(weightKg - previousWeightKg) >= WEIGHT_CHANGE_KG) {

    previousWeightKg = weightKg;

    sendEvent(
      "cargo_transfer",
      weightKg,
      "kg",
      "weight_updated",
      activeParcel
    );
  }
}

// ---------------- REEFER VOLTAGE MONITORING ----------------

void monitorReeferVoltage() {

  if (millis() - lastVoltageRead < 5000) {
    return;
  }

  lastVoltageRead = millis();

  // ESP32 ADC millivolt reading
  float adcVoltage = analogReadMilliVolts(VOLTAGE_PIN) / 1000.0;

  float actualVoltage = adcVoltage * VOLTAGE_SENSOR_RATIO;

  sendEvent(
    "reefer_power",
    actualVoltage,
    "volt",
    "voltage_measured",
    activeParcel
  );
}

// ---------------- RECEIVE ESP32-2 DATA ----------------

void receiveSafetyData() {

  static String receivedLine = "";

  while (ESP2.available()) {

    char incoming = ESP2.read();

    if (incoming == '\n') {

      receivedLine.trim();

      if (receivedLine.length() > 0) {

        JsonDocument doc;

        DeserializationError error =
          deserializeJson(doc, receivedLine);

        if (!error) {

          // Forward ESP32-2 JSON to the main USB Serial.
          Serial.println(receivedLine);

        } else {
          Serial.println("Invalid safety JSON received");
        }
      }

      receivedLine = "";

    } else {

      if (receivedLine.length() < 1000) {
        receivedLine += incoming;
      }
    }
  }
}

// ---------------- SETUP ----------------

void setup() {

  Serial.begin(115200);

  // Shared SPI bus for both RFID readers
  SPI.begin(18, 19, 23);

  cargoRFID.PCD_Init();
  workerRFID.PCD_Init();

  // Servo setup
  gateServo.setPeriodHertz(50);
  gateServo.attach(SERVO_PIN, 500, 2400);
  gateServo.write(GATE_CLOSED);

  // HX711 setup
  scale.begin(HX711_DT, HX711_SCK);

  scale.set_scale(CALIBRATION_FACTOR);

  if (scale.is_ready()) {
    scale.tare();
    Serial.println("HX711 READY");
  } else {
    Serial.println("HX711 NOT DETECTED");
  }

  // Voltage ADC
  analogReadResolution(12);

  // UART communication with ESP32-2
  ESP2.begin(
    115200,
    SERIAL_8N1,
    ESP2_RX,
    ESP2_TX
  );

  Serial.println("================================");
  Serial.println("PORTGUARD ESP32-1 STARTED");
  Serial.println("================================");
}

// ---------------- MAIN LOOP ----------------

void loop() {

  checkCargoRFID();

  checkWorkerRFID();

  monitorCargoWeight();

  monitorReeferVoltage();

  receiveSafetyData();
}
