# PORTGUARD — Automated Port Operations & Physical–Financial Firewall

**Team:** Aerova  
**Hackathon:** Navutkarsh × Leo Club of Tarapur — Hackathon 1.0  
**Problem Statement ID:** `PS-HW-02`  
**Tagline:** *From Entry to Departure — Fully Monitored, Rule-Based and Billed*

PortGuard is a sensor-assisted port operations monitoring and billing-reconciliation prototype. It combines historical port records with live ESP32-originated operational events, processes incoming data through Node-RED and a Python backend, and applies deterministic checks before an event can contribute to an approved bill.

Rather than acting as a passive parcel-scanning log, PortGuard cross-checks parcel movement, gate-entry evidence, physical-asset usage, quantities, service units, tariffs, verification status and duplicate transmissions. Exceptions can be held for supervisor review, while safety events remain visible without being billed.

---

## 1. Problem Statement — PS-HW-02

Port and parcel operations rely on records generated at gates, weighbridges, inspection points, cargo-handling areas, storage locations and service stations. When these records are incomplete, duplicated, inconsistent or unsupported by sensor evidence, operators may face:

- **Ghost scans:** downstream services recorded without a valid gate-entry event.
- **Duplicate or replayed events:** the same message is transmitted or processed more than once.
- **Missing evidence:** operational records lack device or verification information.
- **Physical inconsistencies:** a parcel appears to move between distant zones too quickly, or an asset appears in multiple places at once.
- **Quantity and tariff irregularities:** invalid quantities, incorrect units or rates can distort billing.
- **Safety events mixed with billing data:** incidents need to be recorded and acted upon without becoming billable services.

### PortGuard's approach

PortGuard connects RFID and sensor inputs to ESP32 controllers. Node-RED receives and forwards event data to the Python operations engine, which validates records against operational rules and tariff information. A manager dashboard presents parcel status, exceptions, service totals and billing information for review.

The project is designed to work with both historical CSV records and live event feeds, allowing a port to integrate existing data sources without requiring an immediate replacement of its complete terminal operating system.

---

## 2. Solution Overview

PortGuard brings together two complementary layers:

1. **Operations and financial layer** — imports historical port records, receives live events, validates operational evidence, detects anomalies, calculates eligible charges and supports supervisor decisions.
2. **Sensor and five-task monitoring layer** — uses two ESP32 controllers and field inputs to monitor gate access, cargo transfer, reefer power, yard-cleaning records and safety conditions.

### Main operational flow

```text
Historical Port CSV ─┐
                     ├─> Node-RED Ingestion ─> PortGuard Operations Engine
Live ESP32 Events ───┘                              │
                                                   ├─ Rule validation
                                                   ├─ Parcel / asset tracking
                                                   ├─ Evidence verification
                                                   ├─ Exception handling
                                                   └─ Tariff-based billing
                                                            │
                                                            v
                                                Manager Dashboard / Review
                                                            │
                                                Approval, Reports & Invoices
```

## 3. System Architecture

### 3.1 Port operations architecture

![PortGuard automated port operations architecture](docs/portguard-operations-architecture.webp)

The operations architecture shows the overall journey from historical and live inputs through Node-RED, the PortGuard engine, manager dashboard, billing and departure approval.

| Component | Responsibility |
|---|---|
| Historical data (`Port.csv`) | Supplies past events, tariff information, zones and asset records. |
| Live simulation / ESP32 inputs | Supplies parcel journey events and measurements. |
| Node-RED ingestion layer | Parses CSV/TXT inputs, validates and deduplicates incoming records, and forwards events. |
| PortGuard operations engine | Applies authority rules, tracks parcel lifecycle, verifies service evidence, calculates charges and handles exceptions. |
| Manager website / dashboard | Presents live tracking, station monitoring, billing, reports and approval controls. |
| Billing engine | Calculates eligible service charges using the configured tariff data. |
| Final approval / departure | Represents the manager-controlled approval stage before departure. |

The eight-stage parcel journey represented in the architecture is:

1. Entry gate
2. Initial weighbridge
3. Inspection
4. Unloading
5. Storage
6. Loading
7. Final weighbridge
8. Exit gate

### 3.2 ESP32 sensor and five-task architecture

![PortGuard sensor and five-task monitoring architecture](docs/portguard-sensor-architecture.webp)

The sensor architecture uses two ESP32-WROOM-32 controllers:

- **ESP32-1 — Operations Controller:** reads operational inputs and controls the servo barrier gate.
- **ESP32-2 — Safety Controller:** monitors safety-related inputs and triggers local buzzer/alert outputs.

The architecture routes ESP32 events to Node-RED over Wi-Fi. Node-RED parses, normalizes, validates and deduplicates sensor data before forwarding it to the PortGuard database and manager dashboard.

#### Field sensors and inputs

| Input / module | Intended role |
|---|---|
| RFID Reader 1 + RFID Reader 2 (MFRC522 / RC522) | Vehicle, worker or cargo identity / gate-event input |
| Load cell + HX711 | Cargo weight measurement |
| Voltage sensor + current sensor | Reefer electrical monitoring and energy measurement |
| MQ-2 + MQ-135 | Gas / environmental safety alerts |
| DHT11 / DHT22 | Temperature and humidity monitoring |
| Push button | Manual event input or operator confirmation |
| Servo motor | Barrier-gate actuation |
| Buzzer | Local safety alert |

The architecture documents the hardware design. The exact availability of every physical sensor, calibrated measurement and field deployment should be assessed against the current prototype build.

### 3.3 Five port tasks

| Task | Input / evidence | PortGuard function |
|---|---|---|
| **1. Gate Pass** | RFID identity and servo barrier | Verify identity and record entry / exit events. |
| **2. Cargo Transfer** | Load cell and HX711 | Capture cargo weight and transfer evidence. |
| **3. Reefer Power** | Voltage and current readings | Record electrical usage for power / energy monitoring and tariff-based charging. |
| **4. Yard Cleaning** | Manual task record | Record task start and completion for supervisor verification. |
| **5. Safety Alert** | MQ-2 / MQ-135, temperature / humidity and manual input | Trigger safety alerts through the buzzer and dashboard; keep safety incidents unbilled. |

---

## 4. PortGuard Physical–Financial Firewall

The central feature is a deterministic rule engine that evaluates operational and billing evidence across parcels, services, assets and zones.

### 4.1 Core checks

1. **Ghost-scan detection** — flags downstream billable services (`cargo_transfer`, `reefer_power`, `yard_cleaning`) if the parcel has no verified `gate_pass`, or if the service is timestamped before the first verified gate entry.
2. **Impossible-travel detection** — flags consecutive events for the same parcel when it appears in two different zones within less than 15 minutes.
3. **Asset twin-conflict detection** — flags the same physical `asset_id` when it is reported against different parcels in different zones within less than 15 minutes.
4. **Statistical quantity-outlier detection** — builds per-service quantity baselines from eligible historical records. For services with at least 10 valid observations, the current implementation flags quantities above `mean + 2.5 × standard deviation`.
5. **Tariff and evidence validation** — checks supported service type, device evidence, unit, positive quantity, configured rate and verification status before an event can become eligible for billing.
6. **Duplicate replay protection** — stores a canonical representation of received messages and ignores repeated messages. Conflicting changes to an existing event are rejected with HTTP `409 Conflict`, subject to the update rules implemented by the backend.
7. **Safety quarantine** — `safety_alert` events remain visible in the operational record but are assigned a charge of **₹0**.

### 4.2 Configured service tariffs

| Service | Unit | Configured rate |
|---|---:|---:|
| `gate_pass` | crossing | ₹40 |
| `cargo_transfer` | tonne | ₹85 |
| `reefer_power` | kWh | ₹12 |
| `yard_cleaning` | minute | ₹5 |
| `safety_alert` | — | ₹0 (never billed) |

These are the rates configured in the current code, not universal or official tariffs for every port. The architecture also describes tariff input from the authority's `Port.csv`; tariff configuration should be reconciled with the dataset and deployment requirements.

### 4.3 Five-stage processing flow

```text
1. INGEST  -> Import historical CSV records and receive live ESP32 events
2. VALIDATE -> Check IDs, duplicates, quantities, units and tariffs
3. VERIFY  -> Check task completion and supporting evidence
4. APPROVE -> Supervisor reviews and approves or holds eligible records
5. BILL    -> Calculate eligible charges using configured port tariffs

Failed mandatory checks -> Exceptions / Holds
```

A held or invalid record is not silently treated as an approved charge. Supervisor decisions are recorded in the backend.

---

## 5. Technology Stack

| Layer | Technologies / components |
|---|---|
| Microcontrollers | 2 × ESP32-WROOM-32 |
| Identification | MFRC522 / RC522 RFID readers |
| Actuation | Servo barrier gate, buzzer |
| Measurement | Load cell + HX711, voltage and current sensors, MQ-2, MQ-135, DHT11 / DHT22 |
| Firmware communication | ESP32 Wi-Fi; UART TX/RX between controllers as represented in the hardware design |
| Edge processing | Node-RED |
| Messaging | MQTT via Mosquitto; HTTP with JSON |
| Backend | Python 3 |
| Database | SQLite (`database/portguard.db`) |
| Interface | Web-based manager dashboard and interactive simulator |
| Testing | Python `unittest` suite |
| Project configuration | `pyproject.toml` (Python 3.10+) |

---

## 6. Repository Structure

The following describes the main project files documented by the existing repository README. Some folders and files may be created locally or supplied separately depending on the current checkout.

```text
Portguard/
├── app/
│   ├── app.html                 # Operations dashboard
│   └── sim.html                 # RFID / live-event simulator
├── node-red/
│   └── flows.json               # Node-RED ingestion and RFID sender flows
├── port-data/
│   └── Port_parcel_1000.csv     # Base historical port dataset
├── tests/
│   └── test_server.py           # Unit and HTTP API integration tests
├── database/
│   └── portguard.db             # SQLite live-state database (created at runtime)
├── docs/
│   ├── portguard-operations-architecture.webp
│   └── portguard-sensor-architecture.webp
├── server.py                    # HTTP API, MQTT subscriber and firewall engine
├── start_demo.sh                # Starts backend and Node-RED when available
├── pyproject.toml               # Project metadata and Ruff configuration
├── README.md
├── LICENSE
└── .gitignore
```

> The database is created by `server.py` when the application starts. Keep generated databases, virtual environments and local secrets out of version control unless there is a specific reason to include them.

---

## 7. Running the Prototype

### Requirements

- Python **3.10 or newer**
- Node-RED (for the Node-RED flow editor and ingestion flow)
- Mosquitto MQTT broker (for MQTT message transport)
- Python MQTT client package `paho-mqtt` (for MQTT subscription)
- A browser to access the dashboard and simulator

The backend can run without Node-RED; the launcher reports when Node-RED is unavailable. MQTT is optional at runtime: the server logs `MQTT off` if the subscriber cannot be started.

### Start the demo

If the repository's `env/` virtual environment has been created and Node-RED is installed:

```bash
chmod +x start_demo.sh
./start_demo.sh
```

The launcher starts the Python receiver on port `8000` and, when the `node-red` command is available, starts Node-RED on port `1880`.

### Run the backend directly

```bash
python3 server.py
```

The server initializes the SQLite database and, when the database has no event records, attempts to import `port-data/Port_parcel_1000.csv`. It then listens on:

```text
http://127.0.0.1:8000
```

### Open the interfaces

| Interface | Local URL | Purpose |
|---|---|---|
| Manager dashboard | `http://localhost:8000/` | Operational overview and billing / exception review |
| RFID simulator | `http://localhost:8000/sim` | Interactive event and sensor-pipeline demonstration |
| Node-RED editor | `http://localhost:1880/` | Inspect and operate the configured flows |

If Node-RED or the MQTT broker is not installed, the Python dashboard and HTTP receiver can still be run independently.

---

## 8. Backend API

The current `server.py` implements these HTTP routes:

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Serves the manager dashboard (`app/app.html`). |
| `GET` | `/sim` | Serves the interactive simulator (`app/sim.html`). |
| `GET` | `/api/rows` | Returns event rows, summary totals, zone aggregates and recent log entries. |
| `GET` | `/api/report` | Returns parcel-level billing and exception summaries. |
| `GET` | `/api/report.csv` | Exports parcel-level report data, or a parcel-specific report when a `parcel` query parameter is supplied. |
| `POST` | `/api/import` | Imports historical CSV content. |
| `POST` | `/api/event` | Receives a live JSON event and applies ingestion and firewall checks. |
| `POST` | `/api/decision` | Records a supervisor `approve` or `hold` decision. |

### Live event transport

- **HTTP:** `POST /api/event`
- **MQTT topic:** `port/events`
- **Node-RED flow:** forwards event data to the local Python receiver and MQTT topic as configured in the flow.

### Event data fields

The backend expects these event columns:

```text
event_id
parcel_id
timestamp
zone
device_id
asset_id
job_id
service
quantity
unit
rate_inr
status
approval
```

A new JSON event should provide the complete set of required fields. The backend converts supplied values to strings before storing them.

Example event structure (illustrative values):

```json
{
  "event_id": "EVT-1001",
  "parcel_id": "PAR-1001",
  "timestamp": "2026-12-27T10:30:00",
  "zone": "Z1",
  "device_id": "ESP32-GATE-01",
  "asset_id": "GATE-01",
  "job_id": "JOB-1001",
  "service": "gate_pass",
  "quantity": "1",
  "unit": "crossing",
  "rate_inr": "40",
  "status": "verified",
  "approval": "approved"
}
```

Use the configured service name, unit and rate for the event type. This example illustrates the expected data shape; it is not a real port transaction.

---

## 9. Dataset and Demonstration Results

The original project documentation identifies `port-data/Port_parcel_1000.csv` as the base dataset, containing **1,000 raw transmissions across 190 parcels**.

### Results reported in the hackathon presentation

| Metric | Reported result |
|---|---:|
| Leakage prevented / blocked value | **₹5,11,934** |
| Firewall holds | ₹1,68,053 |
| Rule blocks | ₹3,43,881 |
| Clean amount shown for comparison | ₹4,88,218 |
| Anomalies flagged | 131 |
| Ghost scans reported | 123 |
| Impossible-travel jumps reported | 11 |
| Duplicate replays blocked | 50 |
| Safety incidents quarantined | 190 |
| Billing for safety incidents | ₹0 |

**Interpretation:** These are results reported in the team's hackathon presentation, not independently audited production savings. The presentation's anomaly total and category counts should be interpreted as reported metrics; categories may overlap, so they should not be added together to recalculate the total.

---

## 10. Dashboard and Operational Capabilities

The architecture and existing project documentation describe the manager-facing system as providing:

- Live task and parcel status
- Parcel timeline and zone-wise activity
- Sensor readings and station monitoring
- Exception / firewall hold visibility
- Supervisor approval and hold decisions
- Service-wise and zone-wise billing information
- Parcel reports and CSV export
- Safety alerts and notifications
- Historical and live operational views

The backend exposes the event, summary, zone and report data required by these views. The exact set of rendered widgets depends on the current dashboard implementation.

---

## 11. Business Model and Target Users

### Target users

- Regional ports
- Inland Container Depots (ICDs)
- Cold-chain and reefer yards
- Multi-vendor cargo hubs
- Port operators and operations managers
- Supervisors responsible for gate, cargo and service verification

### Proposed revenue model

- **Per-zone SaaS subscription:** operational monitoring, reconciliation and reporting.
- **Per-gate IoT connector licensing:** integration of RFID and sensor-equipped gates.
- **Integration-friendly adoption:** use existing CSV logs and MQTT / HTTP feeds instead of requiring an immediate replacement of the terminal operating system.

These are proposed business-model directions from the hackathon presentation.

---

## 12. Prototype Status

The hackathon presentation describes the following prototype capabilities:

- Python and SQLite receiver running on port `8000`
- Node-RED flows available on port `1880`
- RFID and dual-ESP32 simulator accessible at `/sim`
- Historical CSV ingestion and live event pipeline
- Firewall checks and billing reconciliation
- Supervisor hold / approval workflow
- Automated unit and HTTP API integration tests, with the presentation reporting a passing test suite

The sensor architecture documents the intended dual-ESP32 hardware arrangement and its field inputs. Hardware calibration, end-to-end operation with physical sensors, multi-port deployment and production validation should be reported separately as they are completed.

---

## 13. Roadmap

These are proposed next steps, not claims that the capabilities are already implemented:

1. **Cryptographic audit trail:** add a SHA-256 hash-chain to strengthen event integrity and support multi-party dispute review.
2. **Predictive dwell-time monitoring:** develop dwell-time and service-level alerting from parcel movement history.
3. **Hardware integration and calibration:** validate RFID reads, weight measurement, reefer electrical measurements and environmental sensors against reference instruments.
4. **Reliable edge connectivity:** improve buffering, retry handling and recovery when Wi-Fi, Node-RED or MQTT connectivity is interrupted.
5. **Multi-port deployment:** introduce port-specific configuration, access control and centralized monitoring.
6. **Operational validation:** test with representative port workflows and verified tariff schedules before any real billing or gate-control deployment.

---

## 14. Testing

Run the Python test suite from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

For a complete demonstration, test these paths as well:

- Import the historical CSV dataset.
- Submit a valid live event.
- Submit a repeated event and confirm replay handling.
- Submit a conflicting event update and confirm rejection.
- Trigger a ghost-scan or impossible-travel condition.
- Review the resulting hold in the dashboard.
- Apply a supervisor decision.
- Export a parcel report.
- Confirm that safety events remain unbilled.

---

## 15. Safety, Deployment and Data Notes

- The current server binds to `127.0.0.1`; it is configured for local demonstration, not direct public deployment.
- The current backend includes permissive CORS headers. Add authentication, authorization, transport security and restrictive origin policies before exposing it to a network.
- A manager approval in a prototype should not be treated as a substitute for port authority procedures.
- Sensor readings need calibration and plausibility checks before they are used as operational or billing evidence.
- Keep real credentials, broker passwords and sensitive operational records out of public repositories.
- Validate tariff schedules with the relevant port authority before using the system for financial settlement.

---

## 16. Team

**Team Aerova**  
**Project:** PortGuard  
**Problem Statement:** PS-HW-02  
**Event:** Navutkarsh × Leo Club of Tarapur — Hackathon 1.0

---

## 17. License

See the [`LICENSE`](LICENSE) file in this repository.

---

<p align="center">
  <strong>PORTGUARD — From Entry to Departure.</strong><br>
  <em>Monitor the operation. Verify the evidence. Protect the billing.</em>
</p>
