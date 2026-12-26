"""Portguard: portguard.db is the live state. Run: python server.py  ->  http://localhost:8000"""
import csv, io, json, sqlite3, threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
COLS = "event_id,parcel_id,timestamp,zone,device_id,asset_id,job_id,service,quantity,unit,rate_inr,status,approval".split(",")
db = sqlite3.connect(HERE / "port-data" / "portguard.db", check_same_thread=False)
db.row_factory = sqlite3.Row
lock = threading.RLock()
db.executescript(f"""
CREATE TABLE IF NOT EXISTS events({",".join(c + " TEXT" for c in COLS)}, decision TEXT DEFAULT '', PRIMARY KEY(event_id));
CREATE TABLE IF NOT EXISTS seen(message TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS log(n INTEGER PRIMARY KEY, time TEXT, text TEXT);
""")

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
    r = db.execute("SELECT * FROM events WHERE event_id=?", (eid,)).fetchone()
    if not r or choice not in ("approve", "hold") or r["service"] == "safety_alert":
        return 400, "That record cannot be approved or held"
    if choice == "approve":
        db.execute("UPDATE events SET approval='approved', decision='approve' WHERE event_id=?", (eid,))
    else:
        db.execute("UPDATE events SET decision='hold' WHERE event_id=?", (eid,))
    note(f"{eid}: supervisor chose {choice}")
    return 200, f"{eid}: {choice} saved"

class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self.send(200, (HERE / "app" / "app.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/rows":
            with lock:
                rows = [dict(r) for r in db.execute("SELECT * FROM events")]
                log = [dict(r) for r in db.execute("SELECT time,text FROM log ORDER BY n DESC LIMIT 8")]
            return self.send(200, {"rows": rows, "log": log})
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
                        code, text = ingest(m, True)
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
                    note(ingest(json.loads(msg.payload), True)[1])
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
