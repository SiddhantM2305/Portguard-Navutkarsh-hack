# Portguard — Multi-Port Physical–Financial Firewall

Portguard reconciles historical port parcel logs (`port-data/Port_parcel_1000.csv` and additional uploaded CSVs) with real-time multi-port telemetry over HTTP (`POST /api/event`) and MQTT (`port/events`), persisting live state in `database/portguard.db`.

## What Makes Portguard Different from Standard Parcel Scanners

Standard parcel tracking systems log scans passively (`Scan -> Timestamp -> Location`). Portguard acts as a **deterministic billing and operational firewall** across 6 port zones (`Z1`–`Z6`) and 5 operations (`gate_pass`, `cargo_transfer`, `reefer_power`, `yard_cleaning`, `safety_alert`):

1. **Ghost-Scan Detection:** Flags downstream billable services (`cargo_transfer`, `reefer_power`, `yard_cleaning`) that lack a verified `gate_pass` or are timestamped before entry.
2. **Impossible-Travel Firewall:** Flags consecutive scans for the same `parcel_id` across distinct zones within 15 minutes.
3. **Asset Twin Conflict Detection:** Flags the same physical `asset_id` (crane, forklift, reefer) reporting from two different zones within 15 minutes.
4. **Statistical Quantity Outlier Detection:** Learns per-service baselines (`mean + 2.5 * sd`) from loaded logs and holds abnormal quantity spikes for supervisor review.
5. **Tariff, Evidence & Replay Protection:** Blocks missing `device_id`, wrong units, zero/invalid quantities, tariff mismatches, unverified statuses, duplicate message replays (`seen` hash table), and conflicting `event_id` mutations (`409 Conflict`).
6. **Safety Quarantine:** Keeps `safety_alert` events strictly unbilled (`₹0`) while preserving full audit visibility.

## Project Structure

- `server.py` — HTTP API, MQTT subscriber, SQLite persistence (`database/portguard.db`), billing rules, and cross-event firewall engine.
- `app/app.html` — Operations dashboard with leakage KPIs, Live Multi-Port Firewall Simulator, supervisor override queue, zone breakdown, and parcel timeline.
- `app/sim.html` — Interactive RFID sensor conveyor & Node-RED live pipeline simulator (`/sim`).
- `node-red/flows.json` — Node-RED flows (`Portguard` + `RFID Gate Sender` tab forwarding scans to `http://127.0.0.1:8000/api/event` and MQTT `port/events`).
- `start_demo.sh` — Launches both Portguard (`:8000`) and Node-RED (`:1880`) together.
- `port-data/Port_parcel_1000.csv` — Base port telemetry dataset (1,000 raw transmissions across 190 parcels).
- `tests/test_server.py` — Automated unit and HTTP API integration tests.

## Quick Start

```bash
./start_demo.sh
```

Or run the receiver standalone:

```bash
env/bin/python server.py
```

Open `http://localhost:8000` (Dashboard), `http://localhost:8000/sim` (RFID + Node-RED Simulator), and `http://localhost:1880` (Node-RED Flow Editor).

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
