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
ISSUES = [
    "ac", "tap", "geyser", "washing_machine", "fridge", "appliance", "purifier",
    "pest", "sofa", "cleaning", "kitchen", "bathroom", "fan", "electrical",
    "carpentry", "painting", "other",
]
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
For a photo without a customer description, identify the visible object family in issue_type even when no fault is visible. Do not infer a hidden fault from a still photo. The application enforces a category-specific clarification for recognized supported objects.
For every status except recommend, service_id must be none. For recommend, select exactly one service_id and leave question empty. Clarification questions must be short and ask only what is needed. Keep summary plain, brief, and free of prices or diagnosis claims."""

# These rules belong to the application, not Gemini. A still photo can identify
# an object without establishing which service or fault the customer needs.
PHOTO_ONLY_CLARIFICATIONS = {
    "tap": {
        "question": "What is happening with the tap?",
        "summary": "I can see a tap, but need to know what you need fixed.",
        "options": [
            {"label": "Water leaking from the tap", "detail": "The leak is at the faucet or handle.", "service_id": "tap_repair"},
            {"label": "Water leaking below the sink", "detail": "The leak is from the pipe or basin below.", "service_id": "wash_basin_leakage"},
            {"label": "Tap is not working properly", "detail": "The tap is stuck, loose or not working as expected.", "service_id": "tap_repair"},
            {"label": "Not sure", "detail": "A plumber can assess it and provide a quote.", "service_id": "plumber_consultation"},
        ],
    },
    "ac": {
        "question": "What do you need help with on the AC?",
        "summary": "I can see an AC, but a photo alone does not show which service you need.",
        "options": [
            {"label": "Not cooling", "detail": "The AC runs, but the room stays warm.", "service_id": "ac_repair"},
            {"label": "Water leaking", "detail": "Water is dripping from the AC unit.", "service_id": "ac_repair"},
            {"label": "Routine servicing", "detail": "It needs regular cleaning and servicing.", "service_id": "ac_service"},
            {"label": "Not sure", "detail": "Start with a fault check-up.", "service_id": "ac_repair"},
        ],
    },
    "appliance": {
        "question": "Which appliance do you need help with?",
        "summary": "Choose the appliance so I can show its listed service.",
        "options": [
            {"label": "Geyser", "detail": "Geyser fault check-up.", "service_id": "geyser"},
            {"label": "Washing machine", "detail": "Washing machine check-up before repair.", "service_id": "washing_machine"},
            {"label": "Refrigerator", "detail": "Refrigerator fault check-up.", "service_id": "fridge"},
            {"label": "Water purifier", "detail": "Purifier service or repair check-up.", "service_id": "purifier"},
            {"label": "Another appliance / not sure", "detail": "There is no exact appliance listing for that selection yet.", "result_status": "unsupported"},
        ],
    },
    "geyser": {
        "question": "What is happening with the geyser?",
        "summary": "I can see a geyser, but need to know which service you need.",
        "options": [
            {"label": "No hot water or not heating", "detail": "Check the geyser fault before repair.", "service_id": "geyser"},
            {"label": "Water is leaking", "detail": "Have the geyser fault checked.", "service_id": "geyser"},
            {"label": "Needs routine servicing", "detail": "Interior and exterior cleaning with descaling.", "service_id": "geyser_service"},
            {"label": "Not sure", "detail": "Start with a geyser check-up.", "service_id": "geyser"},
        ],
    },
    "washing_machine": {
        "question": "What do you need help with on the washing machine?",
        "summary": "I can see a washing machine, but a photo alone does not show which service you need.",
        "options": [
            {"label": "It is not working properly", "detail": "Start with a fault check-up before repair.", "service_id": "washing_machine"},
            {"label": "It is leaking or not draining", "detail": "A professional can diagnose the fault and quote before repair.", "service_id": "washing_machine"},
            {"label": "Needs a deep clean", "detail": "Jet service for compatible top-load and front-load machines.", "service_id": "washing_machine_jet"},
            {"label": "Not sure", "detail": "Start with a washing machine check-up.", "service_id": "washing_machine"},
        ],
    },
    "fridge": {
        "question": "What is happening with the refrigerator?",
        "summary": "I can see a refrigerator, but need to know which service you need.",
        "options": [
            {"label": "Not cooling properly", "detail": "Start with a refrigerator check-up.", "service_id": "fridge"},
            {"label": "Leaking or making unusual noise", "detail": "A professional can check the fault and quote for repair.", "service_id": "fridge"},
            {"label": "Not sure", "detail": "Start with a refrigerator check-up.", "service_id": "fridge"},
        ],
    },
    "purifier": {
        "question": "What do you need for the water purifier?",
        "summary": "I can see a water purifier, but need to know which service you need.",
        "options": [
            {"label": "Repair or low water flow", "detail": "The repair check-up identifies what needs work.", "service_id": "purifier"},
            {"label": "Filter check or replacement", "detail": "Choose the appropriate filter option on the service card.", "service_id": "purifier"},
            {"label": "Not sure", "detail": "Start with a purifier check-up.", "service_id": "purifier"},
        ],
    },
    "pest": {
        "question": "Which pest do you need treated?",
        "summary": "I can see a pest, but need to confirm whether the Bengaluru listing covers it.",
        "options": [
            {"label": "Cockroaches in the kitchen or bathroom", "detail": "This is the pest-control scope listed in the catalogue.", "service_id": "pest"},
            {"label": "Another pest or not sure", "detail": "There is no exact matching pest listing for this selection.", "result_status": "unsupported"},
        ],
    },
    "sofa": {
        "question": "What do you need done with the sofa?",
        "summary": "I can see a sofa, but a photo alone does not tell me which service you need.",
        "options": [
            {"label": "Clean a fabric sofa", "detail": "Fabric or cloth sofa cleaning.", "service_id": "sofa"},
            {"label": "Repair, leather care or another issue", "detail": "There is no exact matching sofa service in this catalogue.", "result_status": "unsupported"},
            {"label": "Not sure", "detail": "There is no sofa assessment service listed here yet.", "result_status": "unsupported"},
        ],
    },
    "cleaning": {
        "question": "Which area needs cleaning?",
        "summary": "Choose the area so I can show its listed cleaning service.",
        "options": [
            {"label": "Kitchen", "detail": "Kitchen cleaning service.", "service_id": "kitchen"},
            {"label": "Bathroom", "detail": "Bathroom cleaning service.", "service_id": "bathroom"},
            {"label": "Sofa", "detail": "Fabric sofa cleaning service.", "service_id": "sofa"},
            {"label": "Another area / not sure", "detail": "There is no exact matching cleaning listing for this selection.", "result_status": "unsupported"},
        ],
    },
    "kitchen": {
        "question": "What do you need done in the kitchen?",
        "summary": "I can see a kitchen, but need to know which service you need.",
        "options": [
            {"label": "Kitchen cleaning", "detail": "Kitchen cleaning service.", "service_id": "kitchen"},
            {"label": "Cockroach treatment", "detail": "Kitchen or bathroom cockroach-control listing.", "service_id": "pest"},
            {"label": "Another issue / not sure", "detail": "There is no exact matching service for this selection.", "result_status": "unsupported"},
        ],
    },
    "bathroom": {
        "question": "What do you need done in the bathroom?",
        "summary": "I can see a bathroom, but need to know which service you need.",
        "options": [
            {"label": "Bathroom cleaning", "detail": "Bathroom cleaning service.", "service_id": "bathroom"},
            {"label": "Cockroach treatment", "detail": "Kitchen or bathroom cockroach-control listing.", "service_id": "pest"},
            {"label": "Tap or basin leak", "detail": "Wash-basin leakage repair listing.", "service_id": "wash_basin_leakage"},
            {"label": "Another issue / not sure", "detail": "There is no exact matching service for this selection.", "result_status": "unsupported"},
        ],
    },
    "fan": {
        "question": "What do you need done with the fan?",
        "summary": "I can see a fan, but need to know whether it needs cleaning or repair.",
        "options": [
            {"label": "Clean the fan", "detail": "Ceiling fan cleaning service, not electrical repair.", "service_id": "fan_cleaning"},
            {"label": "The fan is not working", "detail": "Fan repair service; any parts or extra work require a quote.", "service_id": "fan_repair"},
            {"label": "Not sure", "detail": "An electrician consultation includes assessment and a quote.", "service_id": "electrician_consultation"},
        ],
    },
    "electrical": {
        "question": "What do you need help with electrically?",
        "summary": "I can see an electrical fitting, but need to know the task.",
        "options": [
            {"label": "A switch is not working", "detail": "Switch replacement or installation options.", "service_id": "switch_replace"},
            {"label": "A fan is not working", "detail": "Fan repair options; not fan cleaning.", "service_id": "fan_repair"},
            {"label": "Another electrical fault", "detail": "Electrical repair scope and quote require professional assessment.", "service_id": "electrician_consultation"},
            {"label": "Fan needs cleaning", "detail": "Fan cleaning is listed separately from electrical work.", "service_id": "fan_cleaning"},
            {"label": "Not sure", "detail": "An electrician consultation includes assessment and a quote.", "service_id": "electrician_consultation"},
        ],
    },
    "carpentry": {
        "question": "What do you need done with the furniture or woodwork?",
        "summary": "I can see woodwork, but need to know the task before matching a service.",
        "options": [
            {"label": "Repair or adjustment", "detail": "A carpenter assesses the work and provides a quote.", "service_id": "carpenter"},
            {"label": "Assembly or installation", "detail": "A carpenter assesses the work and provides a quote.", "service_id": "carpenter"},
            {"label": "Not sure", "detail": "Start with a carpenter consultation.", "service_id": "carpenter"},
        ],
    },
    "painting": {
        "question": "What painting work do you need?",
        "summary": "I can see a wall, but the area and finish need to be specified.",
        "options": [
            {"label": "Paint a room or wall", "detail": "The area and wall condition require assessment for a final quote.", "service_id": "painting"},
            {"label": "Touch-up or repaint", "detail": "The area and wall condition require assessment for a final quote.", "service_id": "painting"},
            {"label": "Not sure", "detail": "A professional needs to assess the area and provide a quote.", "service_id": "painting"},
        ],
    },
}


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
    result = {
        "status": value["status"],
        "recommendations": recommendations,
        "question": value["question"] if value["status"] == "clarify" else "",
        "issue_type": value["issue_type"],
        "summary": summary,
        "tools": tool_names,
        "ai": {"used": True, "model": client.model, "latency_ms": latency_ms},
    }
    if value["status"] == "clarify" and value["issue_type"] in PHOTO_ONLY_CLARIFICATIONS:
        result["clarification_options"] = PHOTO_ONLY_CLARIFICATIONS[value["issue_type"]]["options"]
    return result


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
        "task": "Identify the visible object family and classify only the issue described or clearly visible. Do not infer a hidden fault from an object photo. For photo-only requests, set issue_type to the recognized family (tap, ac, geyser, washing_machine, fridge, appliance, purifier, pest, sofa, cleaning, kitchen, bathroom, fan, electrical, carpentry, or painting) even if the problem is uncertain. The application deterministically asks the relevant clarification for recognized supported families. Recommend only one exact catalogue service when the image and customer note establish a clear need.",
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
    if not req.description.strip() and value["status"] != "safety":
        rule = PHOTO_ONLY_CLARIFICATIONS.get(value["issue_type"])
        if rule:
            # Object recognition is model-assisted; whether a still photo contains
            # enough information to choose a service is an application rule.
            value = {
                **value,
                "status": "clarify",
                "service_id": "none",
                "question": rule["question"],
                "summary": rule["summary"],
            }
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