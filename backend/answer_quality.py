"""Shared presentation/integrity rules for every chatbot response path."""
import re

MISSING_CLASSIFICATIONS = {None, "", "unknown", "unavailable", "unclassified", "missing", "unspecified", "null"}


def normalize_limitations(value):
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        return list(dict.fromkeys(text for child in value.values() for text in normalize_limitations(child)))
    if isinstance(value, (list, tuple)):
        return list(dict.fromkeys(text for child in value for text in normalize_limitations(child)))
    return []


def require_complete_prose(text):
    if not isinstance(text, str) or not text.strip() or not re.search(r'[.!?][\s”"\')\]]*$', text):
        raise ValueError("incomplete_prose")
    return text.strip()


def reject_retention_causality(text):
    causal = r"\b(caus\w*|driv\w*|drives?|leads? to|results? in|increases?|reduces?|improves?|affects?|impacts?|influenc\w*|boosts?|determines?|primary drivers?|biggest drivers?)\b"
    outcome = r"\b(churn|retention|repeat (bookings?|usage|orders?|intentions?)|rebooking|booking intentions?|future booking)\b"
    for sentence in re.split(r"[.!?]", text.lower()):
        if ((re.search(causal + r".{0,100}" + outcome, sentence) or re.search(outcome + r".{0,100}" + causal, sentence))
                and not re.search(r"\b(cannot|does not|do not|not established|unavailable|not measured)\b", sentence)):
            raise ValueError("unsupported_retention_causality")
