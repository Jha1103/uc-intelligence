"""UC Home Assist prototype: catalogue-grounded routes and Gemini issue labels."""
from __future__ import annotations

import base64
import binascii
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .gemini_client import GeminiClient, GeminiError, GeminiQuotaError, GeminiTimeout

router = APIRouter()
CATALOGUE = json.loads(Path(__file__).with_name("home_assist_catalogue.json").read_text())
SERVICES = {item["id"]: item for item in CATALOGUE["services"]}
STATUSES = ["recommend", "clarify", "unsupported", "no_service", "safety", "unrecognizable"]
ISSUES = ["ac", "tap", "pest", "sofa", "appliance", "cleaning", "other"]
SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": STATUSES},
        "service_id": {"type": "string", "enum": ["none", *SERVICES]},
        "question": {"type": "string"},
        "issue_type": {"type": "string", "enum": ISSUES},
        "summary": {"type": "string"},
    },
    "required": ["status", "service_id", "question", "issue_type", "summary"],
    "additionalProperties": False,
}
SYSTEM = """You classify one customer's household need against the supplied Bengaluru Urban Company catalogue.
Return only the required structured fields. Choose a service_id only from the catalogue in the user message.
Do not generate prices, inclusions, availability, links, or service names. The application gets those facts from its catalogue.
Use recommend only when one exact listed service fits. Use clarify when one important answer is needed before choosing among services (for example, AC symptom or a gendered service option). Use unsupported if no catalogue service fits. Use no_service if professional service is not needed. Use safety for urgent hazards; do not recommend a routine service for emergencies. Use unrecognizable when an image cannot be understood.
For every status except recommend, service_id must be none. For recommend, select exactly one service_id and leave question empty. Clarification questions must be short and ask only what is needed. Keep summary plain, brief, and free of prices or diagnosis claims."""


class Need(BaseModel):
    message: str = Field(min_length=2, max_length=1200)


class Share(BaseModel):
    service_ids: list[str] = Field(min_length=1, max_length=1)


class PhotoNeed(BaseModel):
    image_data: str = Field(min_length=100, max_length=870000)
    mime_type: str = Field(min_length=1, max_length=24)
    description: str = Field(default="", max_length=500)


def service_match(service_id: str) -> str:
    """Validate one model or shortcut service ID against the catalogue."""
    if not isinstance(service_id, str) or service_id not in SERVICES:
        raise ValueError("invalid_service_id")
    return service_id


def rate_card(service_id: str) -> dict:
    """Return the verified catalogue record. Gemini never supplies these facts."""
    return dict(SERVICES[service_match(service_id)])


def share_recommendation(service_id: str) -> dict:
    service_id = service_match(service_id)
    service = SERVICES[service_id]
    path = "/prototype?" + urlencode({"services": service_id, "v": CATALOGUE["version"], "recipient": "1"})
    return {
        "path": path,
        "text": f"A home service suggestion: {service['name']}. Bengaluru. See the service details and listed pricing. Independent product concept; not an official UC feature.",
        "tools": ["Share Recommendation"],
    }


def _minimize(text: str) -> str:
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email removed]", text)
    return re.sub(r"(?<!\w)\+?\d[\d ().-]{7,}\d", "[number removed]", text)


def _safety_message(text: str) -> bool:
    return bool(re.search(
        r"\b(gas leak|smell of gas|gas smell|sparks?|sparking|electric shock|smoke|fire|burning wire|live wire|flooding near|person trapped)\b",
        text,
        re.I,
    ))


def validate_decision(value: object) -> dict:
    if not isinstance(value, dict) or value.get("status") not in STATUSES:
        raise ValueError("invalid_decision")
    status = value["status"]
    service_id = value.get("service_id")
    question = value.get("question")
    issue_type = value.get("issue_type")
    summary = value.get("summary")
    if service_id != "none" and service_id not in SERVICES:
        raise ValueError("invalid_service_id")
    if issue_type not in ISSUES:
        raise ValueError("invalid_issue_type")
    if not isinstance(question, str) or len(question) > 300:
        raise ValueError("invalid_question")
    if not isinstance(summary, str) or len(summary) > 300:
        raise ValueError("invalid_summary")
    if re.search(r"\d|₹|https?://|\b(?:price|pricing|cost|charge|quote|rupees|INR|Rs\.?)\b", question + " " + summary, re.I):
        raise ValueError("untrusted_catalogue_fact")
    if status == "recommend" and service_id == "none":
        raise ValueError("missing_service_id")
    if status != "recommend" and service_id != "none":
        raise ValueError("unexpected_service_id")
    if status == "clarify" and not question.strip():
        raise ValueError("missing_question")
    return {
        "status": status,
        "service_id": service_id,
        "question": question.strip(),
        "issue_type": issue_type,
        "summary": summary.strip(),
    }


def _catalogue_for_model() -> list[dict]:
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "search_terms": item.get("search_terms", []),
            "inclusions": item.get("inclusions", []),
            "exclusions": item.get("exclusions", []),
        }
        for item in CATALOGUE["services"]
    ]


def _decision_result(value: dict, client: GeminiClient, latency_ms: int, tool_names: list[str]) -> dict:
    service_id = value["service_id"] if value["status"] == "recommend" else None
    recommendations = [rate_card(service_id)] if service_id else []
    if service_id:
        tool_names += ["Service Match", "Rate Card"]
    summary = value["summary"]
    if value["status"] == "safety":
        summary = (
            "Move away from the hazard and keep others clear. Do not touch the appliance or switches. "
            "Contact local emergency services or your utility provider from a safe place."
        )
    return {
        "status": value["status"],
        "recommendations": recommendations,
        "question": value["question"] if value["status"] == "clarify" else "",
        "issue_type": value["issue_type"],
        "summary": summary,
        "tools": tool_names,
        "ai": {"used": True, "model": client.model, "latency_ms": latency_ms},
    }


def need_assessment(req: Need, client=None) -> dict:
    """Ask Gemini for a structured classification; catalogue owns all service facts."""
    if _safety_message(req.message):
        return {
            "status": "safety", "recommendations": [], "question": "",
            "issue_type": "other",
            "summary": "Move away from the hazard and keep others clear. Do not touch it. Contact local emergency services or your utility provider from a safe place.",
            "tools": ["Need Assessment"], "ai": {"used": False, "model": None},
        }
    client = client or GeminiClient.from_env()
    if client is None:
        raise GeminiError("not_configured")
    prompt = json.dumps({"catalogue": _catalogue_for_model(), "customer_need": _minimize(req.message)}, ensure_ascii=False)
    started = time.monotonic()
    raw = client.generate_json(prompt, system=SYSTEM, schema=SCHEMA, max_output_tokens=450)
    value = validate_decision(json.loads(raw))
    return _decision_result(value, client, round((time.monotonic() - started) * 1000), ["Need Assessment"])


def _photo_bytes(req: PhotoNeed) -> bytes:
    supported = {"image/jpeg": b"jpeg", "image/png": b"png", "image/webp": b"webp"}
    if req.mime_type not in supported:
        raise HTTPException(415, "unsupported_image_format")
    # 650,000 image bytes become at most 866,668 Base64 characters.
    if len(req.image_data) > 866668:
        raise HTTPException(413, "photo_too_large")
    try:
        raw = base64.b64decode(req.image_data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "invalid_photo") from None
    if not raw or len(raw) > 650000:
        raise HTTPException(413, "photo_too_large")
    signatures = {
        "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
        "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(raw) > 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
    }
    if not signatures[req.mime_type]:
        raise HTTPException(415, "unsupported_image_format")
    return raw


def assess_photo(req: PhotoNeed, client=None) -> dict:
    _photo_bytes(req)
    from . import public_release, public_limits
    if public_release.enabled():
        import os
        if not public_limits.consume("chat_global", int(os.environ.get("UC_CHAT_GLOBAL_HOURLY", "60")), 3600) or not public_limits.consume(
            "chat_session", int(os.environ.get("UC_CHAT_SESSION_HOURLY", "12")), 3600, public_limits.SESSION.get()
        ):
            raise HTTPException(429, "photo_request_limit")
    client = client or GeminiClient.from_env()
    if client is None:
        raise HTTPException(503, "photo_provider_unavailable")
    prompt = json.dumps({
        "catalogue": _catalogue_for_model(),
        "customer_note": _minimize(req.description),
        "task": "Classify the visible household issue. Do not infer hidden causes. For an AC with unclear symptom, ask whether it is not cooling, leaking, or due routine servicing. For a tap with unclear leak location, ask whether water leaks from the tap or below the sink. Recommend only one exact catalogue service when the image and note make it clear.",
    }, ensure_ascii=False)
    started = time.monotonic()
    try:
        raw = client.generate_json(
            prompt,
            system=SYSTEM,
            schema=SCHEMA,
            max_output_tokens=450,
            image={"mime_type": req.mime_type, "data": req.image_data},
        )
        value = validate_decision(json.loads(raw))
    except GeminiQuotaError:
        raise HTTPException(429, "photo_quota_exhausted") from None
    except GeminiTimeout:
        raise HTTPException(503, "photo_network_failure") from None
    except GeminiError as exc:
        detail = "photo_network_failure" if "connection error" in str(exc).lower() else "photo_analysis_failed"
        raise HTTPException(503, detail) from None
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise HTTPException(422, "photo_unrecognizable") from None
    return _decision_result(value, client, round((time.monotonic() - started) * 1000), ["Need Assessment"])


@router.get("/prototype", include_in_schema=False)
@router.get("/prototype/", include_in_schema=False)
def prototype():
    return FileResponse(Path(__file__).resolve().parents[1] / "frontend/home-assist.html")


@router.get("/api/home-assist/catalogue")
def catalogue():
    return CATALOGUE


@router.get("/api/home-assist/recommendation")
def recommendation(services: str, v: str = ""):
    try:
        service_id = service_match(services)
    except ValueError:
        raise HTTPException(422, "This recommendation link is invalid.") from None
    return {
        "recommendations": [rate_card(service_id)],
        "version": CATALOGUE["version"],
        "version_changed": bool(v and v != CATALOGUE["version"]),
        "share": share_recommendation(service_id),
    }


@router.post("/api/home-assist/share")
def share(req: Share):
    try:
        return share_recommendation(req.service_ids[0])
    except (ValueError, IndexError):
        raise HTTPException(422, "Choose a valid recommendation first.") from None


@router.post("/api/home-assist/photo")
def photo_endpoint(req: PhotoNeed):
    return assess_photo(req)


@router.post("/api/home-assist/assess")
def assess(req: Need):
    from . import public_release, public_limits
    if public_release.enabled():
        import os
        if not public_limits.consume("chat_global", int(os.environ.get("UC_CHAT_GLOBAL_HOURLY", "60")), 3600) or not public_limits.consume(
            "chat_session", int(os.environ.get("UC_CHAT_SESSION_HOURLY", "12")), 3600, public_limits.SESSION.get()
        ):
            raise HTTPException(429, "Request limit reached. Please try again later.")
    try:
        return need_assessment(req)
    except GeminiQuotaError:
        raise HTTPException(429, "The assistant has reached its request allowance. Please try again later.") from None
    except (GeminiError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise HTTPException(503, "The assistant could not verify a recommendation. Please retry. No booking has been made.") from None
