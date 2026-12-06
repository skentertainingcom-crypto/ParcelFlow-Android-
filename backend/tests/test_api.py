import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
os.environ["APP_ACCESS_TOKEN"] = "T" * 48
os.environ["DATABASE_PATH"] = str(Path(tempfile.gettempdir()) / "medkart-ci-test.db")
os.environ["DATABASE_URL"] = ""  # Keep unit tests isolated on SQLite; Neon is tested separately.

from fastapi.testclient import TestClient
from app import main


class FakeResponse:
    def __init__(self, payload=None, body=""):
        self.payload = payload or {}
        self.text = body
        self.status_code = 200

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None


class TrackingApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        main.DB_PATH = Path(self.temp.name) / "test.db"
        main.ACCESS_TOKEN = "T" * 48
        main.init_db()
        self.context = TestClient(main.app)
        self.client = self.context.__enter__()
        self.headers = {"Authorization": "Bearer " + ("T" * 48)}

    def tearDown(self):
        self.context.__exit__(None, None, None)
        self.temp.cleanup()

    def test_shiprocket_crud_auth_and_scan_history(self):
        self.assertEqual(self.client.get("/api/v1/shipments").status_code, 401)
        created = self.client.post("/api/v1/shipments", json={"awb": "TEST12345", "courier": "Shiprocket"}, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        shipment_id = created.json()["id"]
        duplicate = self.client.post("/api/v1/shipments", json={"awb": "TEST12345", "courier": "Shiprocket"}, headers=self.headers)
        self.assertEqual(duplicate.status_code, 409)
        main.fetch_tracking = lambda awb: {"tracking_data": {"track_status": 1, "shipment_track": [{"current_status": "IN TRANSIT", "destination": "Jaipur"}], "shipment_track_activities": [{"date": "2026-12-02", "activity": "Arrived", "location": "Jaipur"}]}}
        refreshed = self.client.post(f"/api/v1/shipments/{shipment_id}/refresh", headers=self.headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertTrue(refreshed.json()["verified"])
        events = self.client.get(f"/api/v1/shipments/{shipment_id}/events", headers=self.headers)
        self.assertEqual(len(events.json()["items"]), 1)
        self.assertEqual(self.client.delete(f"/api/v1/shipments/{shipment_id}", headers=self.headers).status_code, 200)

    def test_bluedart_jwt_and_xml_normalization(self):
        main.BLUE_DART_CLIENT_ID = "test-client"
        main.BLUE_DART_CLIENT_SECRET = "test-secret"
        main.BLUE_DART_LOGIN_ID = "TESTLOGIN"
        main.BLUE_DART_LICENCE_KEY = "TESTLICENCE"
        main.BLUE_DART_TOKEN_CACHE.update(token=None, expires_at=0)

        def fake_get(url, **kwargs):
            if "token/v1/login" in url:
                return FakeResponse(payload={"JWTToken": "test-jwt"})
            xml = "<ShipmentData><Shipment><Status>IN TRANSIT</Status><ExpectedDeliveryDate>04 Dec 2026</ExpectedDeliveryDate><Scans><ScanDetail><Scan>Arrived</Scan><ScanCode>IT</ScanCode><ScanDate>02-Dec-2026</ScanDate><ScanTime>10:30</ScanTime><ScannedLocation>Jaipur</ScannedLocation></ScanDetail></Scans></Shipment></ShipmentData>"
            return FakeResponse(body=xml)

        with patch.object(main.httpx, "get", side_effect=fake_get):
            tracking = main.fetch_bluedart_tracking("TEST12345")
        self.assertEqual(tracking["courier"], "Blue Dart")
        self.assertEqual(tracking["status"], "IN TRANSIT")
        self.assertTrue(tracking["verified"])
        self.assertEqual(tracking["scans"][0]["location"], "Jaipur")

    def test_bluedart_public_page_tracking_parser(self):
        page = """
        <div><label>Status </label><p>In Transit Await Delivery Information</p></div>
        <h4><label>Expected Date of Delivery &nbsp;</label> 04 Dec 2026</h4>
        <table>
          <tr><th>Pickup Date</th><td>02 Dec 2026</td></tr>
          <tr><th>From</th><td>Ahmedabad</td></tr>
          <tr><th>To</th><td>Jaipur</td></tr>
          <tr><th>Location</th><th>Details</th><th>Date</th><th>Time</th></tr>
          <tr><td>Delhi Hub</td><td>Shipment Further Connected</td><td>03 Dec 2026</td><td>16:36</td></tr>
          <tr><td>Ahmedabad Hub</td><td>Shipment Arrived</td><td>03 Dec 2026</td><td>04:22</td></tr>
        </table>
        """
        with patch.object(main.httpx, "get", return_value=FakeResponse(body=page)):
            tracking = main.fetch_bluedart_public_tracking("TEST12345")
        self.assertEqual(tracking["courier"], "Blue Dart")
        self.assertEqual(tracking["status"], "In Transit Await Delivery Information")
        self.assertEqual(tracking["eta"], "04 Dec 2026")
        self.assertEqual(tracking["origin"], "Ahmedabad")
        self.assertEqual(tracking["destination"], "Jaipur")
        self.assertEqual(tracking["pickup_date"], "02 Dec 2026")
        self.assertTrue(tracking["verified"])
        self.assertEqual(len(tracking["scans"]), 2)
        self.assertEqual(tracking["scans"][0]["location"], "Delhi Hub")
        self.assertEqual(tracking["scans"][0]["date"], "03 Dec 2026 16:36")

    def test_shiprocket_public_page_parser_sorts_latest_scan_first(self):
        page = """
        <ul>
          <li><span>Activity : <activity>OLDER SCAN</activity></span><span>Location : <activity>AHMEDABAD E-TAIL HUB</activity></span><span class="date">05 Dec</span><span class="time">08:19 AM</span></li>
          <li><span>Activity : <activity>NEWER SCAN</activity></span><span>Location : <activity>JAIPUR HUB</activity></span><span class="date">06 Dec</span><span class="time">06:37 AM</span></li>
        </ul>
        """
        with patch.object(main.httpx, "get", return_value=FakeResponse(body=page)):
            tracking = main.fetch_shiprocket_public_tracking("TEST12345", "Blue Dart")
        self.assertTrue(tracking["verified"])
        self.assertEqual(tracking["source"], "Shiprocket public tracking page")
        self.assertEqual(tracking["scans"][0]["location"], "JAIPUR HUB")
        self.assertEqual(tracking["scans"][0]["date"], "2026-12-06 06:37")

    def test_bluedart_refresh_uses_shiprocket_public_page_when_api_denies_permission(self):
        created = self.client.post(
            "/api/v1/shipments",
            json={"awb": "TEST12345", "courier": "Blue Dart"},
            headers=self.headers,
        )
        shipment_id = created.json()["id"]
        permission_denied = {
            "tracking_data": {
                "error": "Unauthorized, You do not have permission to perform this action",
                "track_status": 0,
                "shipment_track": [],
                "shipment_track_activities": [],
            }
        }
        public_result = {
            "awb": "TEST12345",
            "courier": "Blue Dart",
            "source": "Shiprocket public tracking page",
            "status": "SHIPMENT OUTSCANNED TO NETWORK",
            "verified": True,
            "origin": "Not supplied by provider",
            "destination": "Not supplied by provider",
            "eta": "Not supplied by provider",
            "estimated_delivery": "Not supplied by provider",
            "scans": [
                {"date": "2026-12-06 06:37", "location": "JAIPUR HUB", "activity": "SHIPMENT OUTSCANNED TO NETWORK"},
                {"date": "2026-12-05 08:19", "location": "AHMEDABAD E-TAIL HUB", "activity": "SHIPMENT OUTSCANNED TO NETWORK"},
            ],
        }
        with (
            patch.object(main, "fetch_bluedart_tracking", side_effect=main.HTTPException(status_code=503, detail="No Blue Dart API access")),
            patch.object(main, "fetch_tracking", return_value=permission_denied),
            patch.object(main, "fetch_shiprocket_public_tracking", return_value=public_result),
            patch.object(main, "fetch_bluedart_public_tracking", side_effect=AssertionError("Shiprocket public result should be used first")),
            patch.object(main, "fetch_universal_tracking", side_effect=AssertionError("verified public result should stop fallback")),
        ):
            refreshed = self.client.post(f"/api/v1/shipments/{shipment_id}/refresh", headers=self.headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertTrue(refreshed.json()["verified"])
        self.assertEqual(refreshed.json()["scans"][0]["location"], "JAIPUR HUB")

    def test_bluedart_refresh_uses_public_fallback_without_api_credentials(self):
        created = self.client.post(
            "/api/v1/shipments",
            json={"awb": "TEST12345", "courier": "Blue Dart"},
            headers=self.headers,
        )
        shipment_id = created.json()["id"]
        public_result = {
            "awb": "TEST12345",
            "courier": "Blue Dart",
            "status": "In Transit",
            "origin": "Ahmedabad",
            "destination": "Jaipur",
            "eta": "04 Dec 2026",
            "verified": True,
            "scans": [{"location": "Delhi Hub", "activity": "Shipment Further Connected", "date": "03 Dec 2026 16:36"}],
        }
        with (
            patch.object(main, "fetch_bluedart_tracking", side_effect=main.HTTPException(status_code=503, detail="No API credentials")),
            patch.object(main, "fetch_shiprocket_public_tracking", side_effect=main.HTTPException(status_code=404, detail="No public record")),
            patch.object(main, "fetch_bluedart_public_tracking", return_value=public_result),
            patch.object(main, "fetch_universal_tracking", side_effect=AssertionError("fallback should not run")),
        ):
            refreshed = self.client.post(f"/api/v1/shipments/{shipment_id}/refresh", headers=self.headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(refreshed.json()["courier"], "Blue Dart")
        self.assertTrue(refreshed.json()["verified"])
        self.assertEqual(refreshed.json()["scans"][0]["location"], "Delhi Hub")

    def test_bluedart_refresh_uses_shiprocket_fallback_before_universal(self):
        created = self.client.post(
            "/api/v1/shipments",
            json={"awb": "TEST12345", "courier": "Blue Dart"},
            headers=self.headers,
        )
        shipment_id = created.json()["id"]
        shiprocket_payload = {
            "tracking_data": {
                "track_status": 1,
                "shipment_track": [{
                    "courier_name": "Blue Dart",
                    "current_status": "IN TRANSIT",
                    "origin": "Ahmedabad",
                    "destination": "Jaipur",
                }],
                "shipment_track_activities": [{
                    "date": "2026-12-06",
                    "activity": "Arrived at Jaipur hub",
                    "location": "Jaipur",
                }],
            }
        }
        with (
            patch.object(main, "fetch_bluedart_tracking", side_effect=main.HTTPException(status_code=503, detail="No API credentials")),
            patch.object(main, "fetch_bluedart_public_tracking", side_effect=main.HTTPException(status_code=502, detail="Public page unavailable")),
            patch.object(main, "fetch_tracking", return_value=shiprocket_payload) as shiprocket_lookup,
            patch.object(main, "fetch_universal_tracking", side_effect=AssertionError("universal fallback should not run")),
        ):
            refreshed = self.client.post(f"/api/v1/shipments/{shipment_id}/refresh", headers=self.headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertTrue(refreshed.json()["verified"])
        self.assertEqual(refreshed.json()["courier"], "Blue Dart")
        self.assertEqual(refreshed.json()["scans"][0]["location"], "Jaipur")
        shiprocket_lookup.assert_called_once_with("TEST12345")

    def test_delhivery_is_accepted_for_universal_tracking(self):
        response = self.client.post("/api/v1/shipments", json={"awb": "TEST98765", "courier": "Delhivery"}, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["courier"], "Delhivery")

    def test_universal_tracking_response_normalization(self):
        main.SCRAPER_HOSTPORT = "127.0.0.1:8081"
        main.SCRAPER_TOKEN = "test-scraper-token"
        payload = {
            "carrier": "ups", "source": "carrier",
            "result": {
                "status": "IN TRANSIT", "current_stage": "in_transit",
                "expected_delivery": "2026-12-05",
                "events": [{"time": "2026-12-03T10:00:00+05:30", "description": "Arrived at facility", "location": "Jaipur", "stage": "in_transit"}],
            },
            "attempts": [],
        }
        with patch.object(main.httpx, "post", return_value=FakeResponse(payload=payload)):
            tracking = main.fetch_universal_tracking("TEST12345")
        self.assertEqual(tracking["courier"], "ups")
        self.assertEqual(tracking["status"], "IN TRANSIT")
        self.assertTrue(tracking["verified"])
        self.assertEqual(tracking["scans"][0]["location"], "Jaipur")

    def test_universal_engine_uses_https_for_render_host_and_follows_redirects(self):
        main.SCRAPER_HOSTPORT = "parcelflow-scraper.onrender.com"
        main.SCRAPER_TOKEN = "test-scraper-token"
        payload = {
            "carrier": "blue-dart", "source": "carrier",
            "result": {
                "status": "IN TRANSIT",
                "events": [{"time": "2026-12-06T10:00:00+05:30", "description": "Arrived", "location": "Jaipur", "stage": "in_transit"}],
            },
            "attempts": [],
        }
        with patch.object(main.httpx, "post", return_value=FakeResponse(payload=payload)) as request:
            tracking = main.fetch_universal_tracking("TEST12345", "Blue Dart")
        self.assertEqual(tracking["courier"], "blue-dart")
        self.assertTrue(tracking["verified"])
        self.assertEqual(request.call_args.args[0], "https://parcelflow-scraper.onrender.com/v1/track")
        self.assertTrue(request.call_args.kwargs["follow_redirects"])

    def test_delhivery_refresh_uses_universal_engine(self):
        main.SCRAPER_HOSTPORT = "127.0.0.1:8081"
        main.SCRAPER_TOKEN = "test-scraper-token"
        payload = {
            "carrier": "delhivery", "source": "carrier",
            "result": {
                "status": "IN TRANSIT", "current_stage": "in_transit",
                "events": [{"time": "2026-12-03T10:00:00+05:30", "description": "Arrived at facility", "location": "Jaipur", "stage": "in_transit"}],
            },
            "attempts": [],
        }
        created = self.client.post("/api/v1/shipments", json={"awb": "DLV123456789", "courier": "Delhivery"}, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        shipment_id = created.json()["id"]
        with patch.object(main.httpx, "post", return_value=FakeResponse(payload=payload)):
            refreshed = self.client.post(f"/api/v1/shipments/{shipment_id}/refresh", headers=self.headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(refreshed.json()["courier"], "delhivery")
        self.assertTrue(refreshed.json()["verified"])
        self.assertEqual(refreshed.json()["scans"][0]["location"], "Jaipur")


if __name__ == "__main__":
    unittest.main()
