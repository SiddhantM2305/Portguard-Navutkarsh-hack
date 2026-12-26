"""Automated unit and HTTP API tests for Portguard firewall and billing rules."""
import json
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import server


def make_event(**overrides):
    """Build a valid verified port event dict with optional overrides."""
    base = {
        "event_id": "E990001",
        "parcel_id": "P9001",
        "timestamp": "2026-12-26T10:00:00+05:30",
        "zone": "Z1",
        "device_id": "D096",
        "asset_id": "A901",
        "job_id": "J9001",
        "service": "gate_pass",
        "quantity": "1",
        "unit": "crossing",
        "rate_inr": "40",
        "status": "verified",
        "approval": "approved",
    }
    base.update(overrides)
    return base


class PortguardTests(unittest.TestCase):
    """Verify firewall rules, idempotency, supervisor overrides, and HTTP endpoints."""

    def setUp(self):
        """Initialize an isolated in-memory database and ephemeral HTTP server."""
        self.orig_db = server.db
        server.db = sqlite3.connect(":memory:", check_same_thread=False)
        server.db.row_factory = sqlite3.Row
        server.db.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS events({",".join(c + " TEXT" for c in server.COLS)}, decision TEXT DEFAULT '', PRIMARY KEY(event_id));
            CREATE TABLE IF NOT EXISTS seen(message TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS log(n INTEGER PRIMARY KEY, time TEXT, text TEXT);
            """
        )
        csv_path = Path(server.HERE) / "port-data" / "Port_parcel_1000.csv"
        server.import_csv(csv_path.read_text(encoding="utf-8"))
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        """Shut down ephemeral server and restore original database handle."""
        self.srv.shutdown()
        self.srv.server_close()
        server.db.close()
        server.db = self.orig_db

    def request(self, path, body=None):
        """Issue an HTTP GET or JSON POST request to the test server."""
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method="POST" if body is not None else "GET",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_baseline_csv_and_seo_routes(self):
        """Verify baseline import stats, HTML meta tags, simulator, robots.txt, and sitemap.xml."""
        code, html = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn('<meta name="description"', html)
        self.assertIn('property="og:title"', html)
        self.assertIn('rel="canonical"', html)
        self.assertIn("application/ld+json", html)

        sim_code, sim_html = self.request("/sim")
        self.assertEqual(sim_code, 200)
        self.assertIn("RFID GATE", sim_html)

        self.assertEqual(self.request("/robots.txt")[0], 200)
        self.assertEqual(self.request("/sitemap.xml")[0], 200)

        code, body = self.request("/api/rows")
        self.assertEqual(code, 200)
        payload = json.loads(body)
        self.assertGreater(payload["summary"]["firewall_flagged_events"], 0)
        self.assertEqual(len(payload["zones"]), 6)

    def test_ghost_scan_and_supervisor_override(self):
        """Cargo transfer without a verified gate_pass is held until supervisor override."""
        ev = make_event(
            event_id="E991001",
            parcel_id="P9100",
            zone="Z4",
            service="cargo_transfer",
            quantity="30",
            unit="tonne",
            rate_inr="85",
        )
        code, body = self.request("/api/event", ev)
        self.assertEqual(code, 201)
        self.assertIn("Ghost scan: no verified gate_pass", json.loads(body)["result"])

        code, body = self.request("/api/decision", {"event_id": "LIVE-E991001", "decision": "approve"})
        self.assertEqual(code, 200)
        self.assertIn("firewall override", json.loads(body)["result"])

    def test_impossible_travel_and_asset_conflict(self):
        """Cross-zone jumps under 15 minutes and concurrent asset conflicts are quarantined."""
        self.request("/api/event", make_event(event_id="E992001", parcel_id="P9200", zone="Z1", asset_id="A999"))
        code, body = self.request(
            "/api/event",
            make_event(
                event_id="E992002",
                parcel_id="P9200",
                timestamp="2026-12-26T10:03:00+05:30",
                zone="Z6",
                asset_id="A998",
                service="reefer_power",
                quantity="25",
                unit="kWh",
                rate_inr="12",
            ),
        )
        self.assertEqual(code, 201)
        self.assertIn("Impossible travel: Z1→Z6 in 3m", json.loads(body)["result"])

        code, body = self.request(
            "/api/event",
            make_event(
                event_id="E992003",
                parcel_id="P9201",
                timestamp="2026-12-26T10:04:00+05:30",
                zone="Z5",
                asset_id="A999",
                service="cargo_transfer",
                quantity="260",
                unit="tonne",
                rate_inr="85",
            ),
        )
        msg = json.loads(body)["result"]
        self.assertEqual(code, 201)
        self.assertIn("Asset conflict: A999", msg)
        self.assertIn("Quantity outlier: 260", msg)

    def test_replay_and_conflict_rejection(self):
        """Identical replays are ignored (200) while mutated payloads are rejected (409)."""
        ev = make_event(event_id="E993001", parcel_id="P9300")
        self.assertEqual(self.request("/api/event", ev)[0], 201)

        code, body = self.request("/api/event", ev)
        self.assertEqual(code, 200)
        self.assertIn("repeated message ignored", json.loads(body)["result"])

        tampered = dict(ev, rate_inr="999")
        code, body = self.request("/api/event", tampered)
        self.assertEqual(code, 409)
        self.assertIn("conflicting data rejected", json.loads(body)["result"])


if __name__ == "__main__":
    unittest.main()
