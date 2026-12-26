"""Portguard: portguard.db is the live state. Run: python server.py  ->  http://localhost:8000"""
import csv, io, json, math, sqlite3, threading
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
DB_PATH = HERE / "database" / "portguard.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
COLS = "event_id,parcel_id,timestamp,zone,device_id,asset_id,job_id,service,quantity,unit,rate_inr,status,approval".split(",")
db = sqlite3.connect(str(DB_PATH), check_same_thread=False)
db.row_factory = sqlite3.Row
lock = threading.RLock()
db.executescript(f"""
CREATE TABLE IF NOT EXISTS events({",".join(c + " TEXT" for c in COLS)}, decision TEXT DEFAULT '', PRIMARY KEY(event_id));
CREATE TABLE IF NOT EXISTS seen(message TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS log(n INTEGER PRIMARY KEY, time TEXT, text TEXT);
""")

TARIFF = {"gate_pass": ("crossing", 40), "cargo_transfer": ("tonne", 85), "reefer_power": ("kWh", 12), "yard_cleaning": ("minute", 5)}
CROSS_ZONE_MIN_MINUTES = 15.0

def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError):
        return 0.0

def parse_ts(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None

def analyze_firewall(rows):
    """Cross-event physical & statistical checks across all parcels, assets, and services."""
    flags = defaultdict(list)
    by_parcel = defaultdict(list)
    by_asset = defaultdict(list)
    qty_by_service = defaultdict(list)

    for r in rows:
        svc = r["service"]
        if svc == "safety_alert":
            continue
        ts = parse_ts(r["timestamp"])
        by_parcel[r["parcel_id"]].append((ts, r))
        if r["asset_id"]:
            by_asset[r["asset_id"]].append((ts, r))
        t = TARIFF.get(svc)
        q = num(r["quantity"])
        if t and r["unit"] == t[0] and q > 0 and num(r["rate_inr"]) == t[1]:
            qty_by_service[svc].append(q)

    # 1. Ghost scan & impossible travel per parcel
    for parcel_id, evs in by_parcel.items():
        verified_gates = [ts for ts, r in evs if ts and r["service"] == "gate_pass" and r["status"] == "verified"]
        first_gate = min(verified_gates) if verified_gates else None
        for ts, r in evs:
            if r["service"] != "gate_pass":
                if first_gate is None:
                    flags[r["event_id"]].append("Ghost scan: no verified gate_pass")
                elif ts and ts < first_gate:
                    flags[r["event_id"]].append("Ghost scan: billed before gate_pass")

        timed = sorted([(ts, r) for ts, r in evs if ts], key=lambda x: (x[0], x[1]["event_id"]))
        for (t1, r1), (t2, r2) in zip(timed, timed[1:]):
            if r1["zone"] and r2["zone"] and r1["zone"] != r2["zone"]:
                mins = (t2 - t1).total_seconds() / 60.0
                if 0 <= mins < CROSS_ZONE_MIN_MINUTES:
                    flags[r2["event_id"]].append(f"Impossible travel: {r1['zone']}→{r2['zone']} in {mins:.0f}m")

    # 2. Physical asset conflict (same crane/forklift/reefer in two zones within window)
    for asset_id, evs in by_asset.items():
        timed = sorted([(ts, r) for ts, r in evs if ts], key=lambda x: (x[0], x[1]["event_id"]))
        for (t1, r1), (t2, r2) in zip(timed, timed[1:]):
            if r1["parcel_id"] != r2["parcel_id"] and r1["zone"] and r2["zone"] and r1["zone"] != r2["zone"]:
                mins = (t2 - t1).total_seconds() / 60.0
                if 0 <= mins < CROSS_ZONE_MIN_MINUTES:
                    flags[r2["event_id"]].append(f"Asset conflict: {asset_id} in {r1['zone']} & {r2['zone']} ({mins:.0f}m)")

    # 3. Statistical quantity outlier vs port baseline
    stats = {}
    for svc, qs in qty_by_service.items():
        if svc != "gate_pass" and len(qs) >= 10:
            mean = sum(qs) / len(qs)
            sd = math.sqrt(sum((x - mean) ** 2 for x in qs) / len(qs))
            stats[svc] = (mean, mean + 2.5 * sd)

    for r in rows:
        svc = r["service"]
        q = num(r["quantity"])
        if svc == "gate_pass" and q > 1:
            flags[r["event_id"]].append(f"Quantity outlier: {q:g} crossings (expected 1)")
        elif svc in stats and q > stats[svc][1]:
            flags[r["event_id"]].append(f"Quantity outlier: {q:g} {r['unit']} (avg {stats[svc][0]:.0f})")

    return flags

def state(r, fw_flags=None):
    """The one place billing rules live: (colour class, label)."""
    if r["service"] == "safety_alert":
        if r["approval"] == "approved": return "ok", "Safety incident approved, never charged"
        if r["status"] == "verified": return "wait", "Safety incident verified"
        return "safety", "Safety incident, never charged"
    t = TARIFF.get(r["service"])
    if not t: return "bad", "Held: unknown service"
    if not r["device_id"]: return "bad", "Held: device evidence missing"
    if r["unit"] != t[0]: return "bad", "Held: wrong unit"
    if not num(r["quantity"]) > 0: return "bad", "Held: quantity is zero or invalid"
    if num(r["rate_inr"]) != t[1]: return "bad", "Held: rate does not match tariff"
    if r["status"] != "verified": return "bad", "Not billed: verification failed" if r["status"] == "failed" else "Not billed: not yet verified"
    if r["decision"] == "hold": return "wait", "Held by supervisor"
    if fw_flags and r["decision"] != "approve":
        return "wait", "Firewall hold: " + "; ".join(fw_flags)
    if r["approval"] != "approved": return "wait", "Awaiting approval"
    return "ok", "Approved for billing"

def build_summary_and_zones(rows, fw_flags):
    """Aggregate leakage prevention, firewall breakdown, and per-zone operations totals."""
    fw_counts = Counter()
    totals = {
        "total_events": len(rows),
        "approved_inr": 0.0,
        "live_approved_inr": 0.0,
        "awaiting_inr": 0.0,
        "firewall_held_inr": 0.0,
        "hard_blocked_inr": 0.0,
        "firewall_flagged_events": 0,
        "safety_incidents": 0,
    }
    zones = {}
    zone_why = {}

    for r in rows:
        eid = r["event_id"]
        rf = fw_flags.get(eid, [])
        if rf:
            totals["firewall_flagged_events"] += 1
            for f in rf:
                fw_counts[f.split(":")[0]] += 1

        cls, label = state(r, rf)
        val = 0.0 if r["service"] == "safety_alert" else round(num(r["quantity"]) * num(r["rate_inr"]), 2)
        z = r["zone"] or "Unknown"
        zd = zones.setdefault(z, {
            "zone": z, "events": 0, "approved_inr": 0.0, "live_inr": 0.0,
            "held_inr": 0.0, "firewall_alerts": 0, "safety_incidents": 0
        })
        zd["events"] += 1
        if rf:
            zd["firewall_alerts"] += 1

        if r["service"] == "safety_alert":
            totals["safety_incidents"] += 1
            zd["safety_incidents"] += 1
        elif cls == "ok":
            totals["approved_inr"] += val
            zd["approved_inr"] += val
            if eid.startswith("LIVE-"):
                totals["live_approved_inr"] += val
                zd["live_inr"] += val
        elif label.startswith("Firewall hold:"):
            totals["firewall_held_inr"] += val
            zd["held_inr"] += val
            zone_why.setdefault(z, Counter())[label] += 1
        elif cls == "wait":
            totals["awaiting_inr"] += val
            zd["held_inr"] += val
            zone_why.setdefault(z, Counter())[label] += 1
        else:
            totals["hard_blocked_inr"] += val
            zd["held_inr"] += val
            zone_why.setdefault(z, Counter())[label] += 1

    totals["prevented_leakage_inr"] = round(totals["firewall_held_inr"] + totals["hard_blocked_inr"], 2)
    totals["firewall_breakdown"] = dict(fw_counts)
    zone_list = []
    for z in sorted(zones):
        zd = zones[z]
        top = zone_why.get(z, Counter()).most_common(2)
        zd["exceptions"] = "; ".join(f"{k} x{n}" for k, n in top)
        zone_list.append(zd)
    return totals, zone_list

def report():
    """One line per product, built from the live database."""
    out, why = {}, {}
    with lock:
        rows = db.execute("SELECT * FROM events ORDER BY parcel_id").fetchall()
    fw_flags = analyze_firewall(rows)
    for r in rows:
        p = r["parcel_id"]
        line = out.setdefault(p, {"parcel_id": p, **{s + "_inr": 0 for s in TARIFF}, "historical_net_inr": 0,
                                  "live_net_inr": 0, "net_price_inr": 0, "awaiting_approval_inr": 0,
                                  "firewall_held_inr": 0, "safety_incidents": 0})
        cls, label = state(r, fw_flags.get(r["event_id"]))
        value = round(num(r["quantity"]) * num(r["rate_inr"]), 2)
        if r["service"] == "safety_alert":
            line["safety_incidents"] += 1
        elif cls == "ok":
            line[r["service"] + "_inr"] += value
            line["live_net_inr" if r["event_id"].startswith("LIVE-") else "historical_net_inr"] += value
            line["net_price_inr"] += value
        else:
            if label.startswith("Firewall hold:"):
                line["firewall_held_inr"] += value
            elif label == "Awaiting approval":
                line["awaiting_approval_inr"] += value
            why.setdefault(p, Counter())[label] += 1
    for p, line in out.items():
        line["exceptions"] = "; ".join(f"{k} x{n}" for k, n in why.get(p, {}).items())
    return list(out.values())

def records(parcel):
    """Every line of one product, ending with its net price."""
    with lock:
        all_rows = db.execute("SELECT * FROM events ORDER BY timestamp").fetchall()
    fw_flags = analyze_firewall(all_rows)
    rows = [r for r in all_rows if r["parcel_id"] == parcel]
    out = []
    for r in rows:
        cls, label = state(r, fw_flags.get(r["event_id"]))
        out.append({**{c: r[c] for c in COLS}, "billing_state": label,
                    "net_amount_inr": round(num(r["quantity"]) * num(r["rate_inr"]), 2)
                    if cls == "ok" and r["service"] != "safety_alert" else 0})
    out.append({**{c: "" for c in COLS}, "parcel_id": parcel, "billing_state": "NET PRICE",
                "net_amount_inr": round(sum(x["net_amount_inr"] for x in out), 2)})
    return out

def to_csv(lines):
    safe = lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v  # no spreadsheet formulas
    f = io.StringIO()
    if lines:
        w = csv.DictWriter(f, fieldnames=list(lines[0]))
        w.writeheader()
        w.writerows({k: safe(v) for k, v in x.items()} for x in lines)
    return f.getvalue().encode("utf-8")

def note(text):
    db.execute("INSERT INTO log(time,text) VALUES(?,?)", (datetime.now().strftime("%H:%M:%S"), text))

def ingest(m, live):
    """Apply one message. Returns (HTTP code, explanation)."""
    if not isinstance(m, dict):
        return 400, "Rejected: not a JSON object"
    eid = str(m.get("event_id") or "").removeprefix("LIVE-")
    if not eid:
        return 400, "Rejected: event_id missing"
    old = db.execute("SELECT * FROM events WHERE event_id IN (?,?) ORDER BY event_id DESC", ("LIVE-" + eid, eid)).fetchone()
    new = {c: str(m[c]) for c in COLS if m.get(c) is not None}
    new["event_id"] = eid
    key = json.dumps(new, sort_keys=True)
    # A replay of an earlier message must never undo a later change or a supervisor decision
    if db.execute("SELECT 1 FROM seen WHERE message=?", (key,)).fetchone():
        return 200, eid + ": repeated message ignored"
    if old:
        diff = [c for c in COLS[1:] if c in new and new[c] != old[c]]
        if any(c not in ("status", "approval") for c in diff):
            return 409, eid + ": conflicting data rejected"
        if old["decision"]:
            diff = [c for c in diff if c != "approval"]
        db.execute("INSERT INTO seen VALUES(?)", (key,))
        for c in diff:
            db.execute(f"UPDATE events SET {c}=? WHERE event_id=?", (new[c], old["event_id"]))
        return 200, eid + (": updated " + ", ".join(f"{c} to {new[c]}" for c in diff) if diff else ": no change")
    if len(new) < len(COLS):
        return 400, eid + ": rejected, fields missing"
    db.execute("INSERT INTO seen VALUES(?)", (key,))
    new["event_id"] = ("LIVE-" if live else "") + eid
    db.execute(f"INSERT INTO events({','.join(COLS)}) VALUES({','.join('?' * len(COLS))})", [new[c] for c in COLS])
    return 201, new["event_id"] + ": new record"

def import_csv(text):
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows or not set(COLS) <= set(rows[0]):
        return 400, "Not a port CSV: expected columns " + ",".join(COLS)
    with lock, db:
        codes = []
        for row in rows:
            code, msg = ingest(row, False)
            codes.append(code)
            if code >= 400:
                note(msg)
        summary = f"Imported {len(rows)} rows: {codes.count(201)} new, {codes.count(200)} repeated or updated, {sum(c >= 400 for c in codes)} rejected"
        note(summary)
    return 200, summary

def decide(m):
    eid, choice = m.get("event_id"), m.get("decision")
    all_rows = db.execute("SELECT * FROM events").fetchall()
    fw_flags = analyze_firewall(all_rows)
    r = next((row for row in all_rows if row["event_id"] == eid), None)
    if not r or choice not in ("approve", "hold") or state(r, fw_flags.get(eid))[0] not in ("ok", "wait"):
        return 400, "That record cannot be approved or held"
    if choice == "approve":
        db.execute("UPDATE events SET approval='approved', decision='approve' WHERE event_id=?", (eid,))
    else:
        db.execute("UPDATE events SET decision='hold' WHERE event_id=?", (eid,))
    override = " (firewall override)" if choice == "approve" and fw_flags.get(eid) else ""
    note(f"{eid}: supervisor chose {choice}{override}")
    return 200, f"{eid}: {choice} saved{override}"

def ingest_with_firewall(m, live):
    """Ingest one live event and annotate response with any triggered firewall flags."""
    code, text = ingest(m, live)
    if code in (200, 201):
        eid = str(m.get("event_id") or "").removeprefix("LIVE-")
        all_rows = db.execute("SELECT * FROM events").fetchall()
        fw_flags = analyze_firewall(all_rows)
        target_eid = ("LIVE-" + eid) if any(r["event_id"] == "LIVE-" + eid for r in all_rows) else eid
        rf = fw_flags.get(target_eid, [])
        if rf and code == 201:
            text = f"{text} — Firewall hold: {'; '.join(rf)}"
        elif rf and ": repeated message ignored" not in text and ": no change" not in text:
            text = f"{text} — Firewall hold: {'; '.join(rf)}"
    return code, text

class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, kind="application/json", filename=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.send(204, b"", "text/plain")

    def do_GET(self):
        if self.path == "/":
            return self.send(200, (HERE / "app" / "app.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/sim":
            return self.send(200, (HERE / "app" / "sim.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/robots.txt":
            return self.send(200, (HERE / "robots.txt").read_bytes(), "text/plain; charset=utf-8")
        if self.path == "/sitemap.xml":
            return self.send(200, (HERE / "sitemap.xml").read_bytes(), "application/xml; charset=utf-8")
        url = urlsplit(self.path)
        if url.path == "/api/report":
            return self.send(200, report())
        if url.path == "/api/report.csv":
            parcel = parse_qs(url.query).get("parcel", [""])[0]
            safe_name = "".join(c for c in parcel if c.isalnum())
            return self.send(200, to_csv(records(parcel) if parcel else report()), "text/csv; charset=utf-8",
                             f"portguard_{safe_name or 'datasheet'}.csv")
        if self.path == "/api/rows":
            with lock:
                raw_rows = db.execute("SELECT * FROM events").fetchall()
                fw_flags = analyze_firewall(raw_rows)
                rows = [dict(r, state=state(r, fw_flags.get(r["event_id"])),
                             firewall_flags=fw_flags.get(r["event_id"], [])) for r in raw_rows]
                summary, zones = build_summary_and_zones(raw_rows, fw_flags)
                log = [dict(r) for r in db.execute("SELECT time,text FROM log ORDER BY n DESC LIMIT 10")]
            return self.send(200, {"rows": rows, "summary": summary, "zones": zones, "log": log})
        self.send(404, {"result": "not found"})

    def do_POST(self):
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
            if self.path == "/api/import":
                code, text = import_csv(body)
            elif self.path in ("/api/event", "/api/decision"):
                m = json.loads(body)
                with lock, db:
                    if self.path == "/api/decision":
                        code, text = decide(m)
                    else:
                        code, text = ingest_with_firewall(m, True)
                        note(text)
            else:
                code, text = 404, "not found"
        except (ValueError, AttributeError):
            code, text = 400, "Rejected: could not read the request"
        self.send(code, {"result": text})

def mqtt_listen():
    try:
        import paho.mqtt.subscribe as subscribe
        def on_message(client, userdata, msg):
            try:
                with lock, db:
                    note(ingest_with_firewall(json.loads(msg.payload), True)[1])
            except ValueError:
                pass
        subscribe.callback(on_message, "port/events", hostname="localhost", qos=1)
    except Exception as e:
        print("MQTT off:", e)

if __name__ == "__main__":
    if not db.execute("SELECT 1 FROM events LIMIT 1").fetchone():
        print(import_csv((HERE / "port-data" / "Port_parcel_1000.csv").read_text(encoding="utf-8"))[1])
    threading.Thread(target=mqtt_listen, daemon=True).start()
    print("Open http://localhost:8000")
    ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
