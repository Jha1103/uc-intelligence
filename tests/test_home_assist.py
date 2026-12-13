"""Home Assist contract tests. Fake model results are regression fixtures, not AI acceptance."""
import base64
import asyncio
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException

from backend.gemini_client import GeminiError, GeminiQuotaError, GeminiTimeout
from backend.home_assist import (
    CATALOGUE, SERVICES, Need, PhotoNeed, Share, assess, assess_photo,
    need_assessment, recommendation, service_match, share, share_recommendation,
)


def decision(status="recommend", service_id="sofa", *, question="", issue_type="sofa", summary="The fabric sofa has stains."):
    return {"status": status, "service_id": service_id, "question": question, "issue_type": issue_type, "summary": summary}


class FakeGemini:
    model = "fixture-only-do-not-count-as-live-ai"

    def __init__(self, response=None, error=None):
        self.response = response or decision()
        self.error = error
        self.image = None
        self.prompt = None

    def generate_json(self, prompt, **kwargs):
        self.prompt = prompt
        self.image = kwargs.get("image")
        if self.error:
            raise self.error
        return json.dumps(self.response)


class HomeAssistTests(unittest.TestCase):
    def test_structured_model_selects_one_catalogue_record_and_catalogue_owns_price(self):
        result = need_assessment(Need(message="My sofa has stains"), FakeGemini())
        self.assertEqual(result["status"], "recommend")
        self.assertEqual([s["id"] for s in result["recommendations"]], ["sofa"])
        self.assertEqual(result["recommendations"][0]["starting_price_inr"], SERVICES["sofa"]["starting_price_inr"])
        self.assertEqual(result["tools"], ["Need Assessment", "Service Match", "Rate Card"])

    def test_non_recommendation_statuses_are_never_overridden(self):
        cases = [
            ("clarify", "none", "Which AC issue are you seeing?", "ac"),
            ("unsupported", "none", "", "other"),
            ("no_service", "none", "", "other"),
            ("unrecognizable", "none", "", "other"),
        ]
        for status, sid, question, issue in cases:
            with self.subTest(status=status):
                result = need_assessment(Need(message="Something is wrong at home"), FakeGemini(decision(status, sid, question=question, issue_type=issue)))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["recommendations"], [])

    def test_safety_is_not_a_commercial_recommendation(self):
        result = need_assessment(Need(message="There are sparks from the switch"))
        self.assertEqual(result["status"], "safety")
        self.assertEqual(result["recommendations"], [])
        self.assertIn("safe place", result["summary"])

    def test_unsupported_model_id_fails_closed_without_catalogue_fallback(self):
        with self.assertRaises(ValueError):
            need_assessment(Need(message="Something unusual"), FakeGemini(decision(service_id="made_up")))

    def test_missing_gemini_does_not_pretend_to_recommend(self):
        with patch("backend.home_assist.GeminiClient.from_env", return_value=None):
            with self.assertRaises(GeminiError):
                need_assessment(Need(message="My sofa has stains"))

    def test_gemini_received_the_structured_catalogue_and_user_issue(self):
        client = FakeGemini()
        need_assessment(Need(message="My fan needs cleaning"), client)
        prompt = json.loads(client.prompt)
        self.assertEqual(prompt["customer_need"], "My fan needs cleaning")
        self.assertIn({"id": "fan_cleaning", "name": SERVICES["fan_cleaning"]["name"], "search_terms": SERVICES["fan_cleaning"]["search_terms"], "inclusions": SERVICES["fan_cleaning"]["inclusions"], "exclusions": SERVICES["fan_cleaning"]["exclusions"]}, prompt["catalogue"])

    def test_photo_clarification_keeps_image_and_returns_no_service_card(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        client = FakeGemini(decision("clarify", "none", question="Is the AC not cooling, leaking, or due for servicing?", issue_type="ac"))
        result = assess_photo(PhotoNeed(image_data=encoded, mime_type="image/jpeg"), client)
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(result["recommendations"], [])
        self.assertEqual(client.image, {"mime_type": "image/jpeg", "data": encoded})

    def test_photo_only_tap_enforces_clarification_and_specific_rate_cards(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        client = FakeGemini(decision("recommend", "plumber", issue_type="tap", summary="A tap is visible."))
        result = assess_photo(PhotoNeed(image_data=encoded, mime_type="image/jpeg"), client)
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(result["recommendations"], [])
        self.assertEqual(result["issue_type"], "tap")
        self.assertEqual([option["label"] for option in result["clarification_options"]], [
            "Water leaking from the tap", "Water leaking below the sink",
            "Tap is not working properly", "Not sure",
        ])
        self.assertEqual([option.get("service_id") for option in result["clarification_options"]], [
            "tap_repair", "wash_basin_leakage", "tap_repair", "plumber_consultation",
        ])
        self.assertEqual(client.image, {"mime_type": "image/jpeg", "data": encoded})

    def test_photo_only_recognized_categories_enforce_clarification(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        from backend.home_assist import PHOTO_ONLY_CLARIFICATIONS
        for issue_type in PHOTO_ONLY_CLARIFICATIONS:
            with self.subTest(issue_type=issue_type):
                result = assess_photo(
                    PhotoNeed(image_data=encoded, mime_type="image/jpeg"),
                    FakeGemini(decision("recommend", "sofa", issue_type=issue_type)),
                )
                self.assertEqual(result["status"], "clarify")
                self.assertEqual(result["recommendations"], [])
                self.assertTrue(result["clarification_options"])
                for option in result["clarification_options"]:
                    if option.get("service_id"):
                        self.assertIn(option["service_id"], SERVICES)

    def test_photo_safety_response_is_not_rewritten_as_category_clarification(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        client = FakeGemini(decision("safety", "none", issue_type="tap", summary="There is an immediate hazard."))
        result = assess_photo(PhotoNeed(image_data=encoded, mime_type="image/jpeg"), client)
        self.assertEqual(result["status"], "safety")
        self.assertEqual(result["recommendations"], [])

    def test_photo_description_can_select_specific_tap_repair_without_forced_question(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        client = FakeGemini(decision("recommend", "tap_repair", issue_type="tap", summary="The customer described a leaking tap."))
        result = assess_photo(PhotoNeed(image_data=encoded, mime_type="image/jpeg", description="Water leaking from the tap"), client)
        self.assertEqual(result["status"], "recommend")
        self.assertEqual(result["recommendations"][0]["id"], "tap_repair")
        self.assertEqual(result["recommendations"][0]["starting_price_inr"], 129)

    def test_photo_recommendation_returns_only_grounded_catalogue_data(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        client = FakeGemini(decision("recommend", "pest", issue_type="pest", summary="Cockroaches are visible near the kitchen counter."))
        result = assess_photo(PhotoNeed(image_data=encoded, mime_type="image/jpeg", description="There are cockroaches in my kitchen."), client)
        self.assertEqual(result["recommendations"], [SERVICES["pest"]])
        self.assertEqual(result["recommendations"][0]["starting_price_inr"], 1199)

    def test_photo_accepts_supported_signatures_and_rejects_false_mime(self):
        examples = {
            "image/jpeg": b"\xff\xd8\xff" + b"x" * 200,
            "image/png": b"\x89PNG\r\n\x1a\n" + b"x" * 200,
            "image/webp": b"RIFF" + b"x" * 4 + b"WEBP" + b"x" * 200,
        }
        for mime, content in examples.items():
            client = FakeGemini()
            encoded = base64.b64encode(content).decode()
            assess_photo(PhotoNeed(image_data=encoded, mime_type=mime), client)
            self.assertEqual(client.image["mime_type"], mime)
        with self.assertRaises(HTTPException) as caught:
            assess_photo(PhotoNeed(image_data=base64.b64encode(examples["image/jpeg"]).decode(), mime_type="image/png"), FakeGemini())
        self.assertEqual(caught.exception.status_code, 415)

    def test_photo_provider_errors_are_distinct(self):
        encoded = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
        photo = PhotoNeed(image_data=encoded, mime_type="image/jpeg")
        for error, status, detail in [
            (GeminiQuotaError("quota"), 429, "photo_quota_exhausted"),
            (GeminiTimeout("timeout"), 503, "photo_network_failure"),
            (GeminiError("connection error: network"), 503, "photo_network_failure"),
            (GeminiError("provider_http_500"), 503, "photo_analysis_failed"),
        ]:
            with self.subTest(detail=detail), self.assertRaises(HTTPException) as caught:
                assess_photo(photo, FakeGemini(error=error))
            self.assertEqual((caught.exception.status_code, caught.exception.detail), (status, detail))

    def test_photo_size_and_format_limits(self):
        too_large = base64.b64encode(b"\xff\xd8\xff" + b"x" * 650000).decode()
        with self.assertRaises(HTTPException) as caught:
            assess_photo(PhotoNeed(image_data=too_large, mime_type="image/jpeg"), FakeGemini())
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (413, "photo_too_large"))
        with self.assertRaises(HTTPException) as caught:
            assess_photo(PhotoNeed(image_data=base64.b64encode(b"not an image" * 30).decode(), mime_type="image/gif"), FakeGemini())
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (415, "unsupported_image_format"))

    def test_scoped_photo_body_limit_allows_base64_request_over_64_kib(self):
        from starlette.requests import Request
        from starlette.responses import JSONResponse
        from backend.api import public_boundary
        from backend.home_assist import PhotoNeed, photo_endpoint

        fake = FakeGemini(decision("recommend", "pest", issue_type="pest"))
        payload = {
            "image_data": base64.b64encode(b"\xff\xd8\xff" + b"x" * 640000).decode(),
            "mime_type": "image/jpeg",
            "description": "",
        }
        body = json.dumps(payload).encode()
        self.assertGreater(len(body), 65536)
        self.assertLess(len(body), 1000000)
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/api/home-assist/photo", "raw_path": b"/api/home-assist/photo",
            "query_string": b"", "root_path": "", "client": ("127.0.0.1", 32123),
            "server": ("127.0.0.1", 80),
            "headers": [(b"host", b"test"), (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
        requests = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            return requests.pop(0) if requests else {"type": "http.disconnect"}

        async def route(request):
            data = await request.body()
            return JSONResponse(photo_endpoint(PhotoNeed.model_validate_json(data)))

        async def exercise():
            request = Request(scope, receive)
            with patch("backend.public_release.enabled", return_value=True), \
                 patch("backend.public_limits.session", return_value="test-session"), \
                 patch("backend.public_limits.consume", return_value=True), \
                 patch("backend.home_assist.GeminiClient.from_env", return_value=fake):
                return await public_boundary(request, route)

        response = asyncio.run(exercise())
        result = json.loads(response.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(result["recommendations"], [])
        self.assertIn("img-src 'self' data:", response.headers["content-security-policy"])
        self.assertNotIn("fonts.googleapis.com", response.headers["content-security-policy"])

    def test_share_url_contains_only_service_id_and_catalogue_version(self):
        result = share_recommendation("pest")
        query = parse_qs(urlparse(result["path"]).query)
        self.assertEqual(set(query), {"services", "v", "recipient"})
        self.assertEqual(query["services"], ["pest"])
        self.assertEqual(query["recipient"], ["1"])
        self.assertNotIn("description", result["path"])
        self.assertNotIn("photo", result["path"])
        self.assertIn("Share Recommendation", result["tools"])

    def test_anonymous_recipient_route_and_invalid_id(self):
        result = recommendation("sofa", CATALOGUE["version"])
        self.assertEqual(result["recommendations"], [SERVICES["sofa"]])
        self.assertFalse(result["version_changed"])
        with self.assertRaises(HTTPException):
            recommendation("unknown")

    def test_service_match_rejects_unverified_id(self):
        with self.assertRaises(ValueError):
            service_match("invented")

    def test_catalogue_records_retain_bengaluru_provenance(self):
        for service in SERVICES.values():
            self.assertEqual(service["city"], "Bengaluru")
            self.assertTrue(service["source_url"].startswith("https://www.urbancompany.com/"))
            self.assertIn(service["verified_on"], {"2026-12-12", "2026-12-13"})

    def test_public_rate_limit_is_preserved(self):
        with patch("backend.public_release.enabled", return_value=True), patch("backend.public_limits.consume", return_value=False):
            with self.assertRaises(HTTPException) as caught:
                assess(Need(message="Fabric sofa stains"))
        self.assertEqual(caught.exception.status_code, 429)

    def test_all_static_assets_are_local_and_present(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "frontend" / "assets"
        for name in ("ac.svg", "deep-clean.svg", "fan.svg", "leaking-tap-example.jpg", "pest.svg", "sofa.svg", "switch.svg", "tap.svg"):
            self.assertTrue((root / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()