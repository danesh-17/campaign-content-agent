"""Deterministic compliance and brand checks. The model writes; these rules decide what can ship.

Everything here is plain code on purpose: a prompt can be talked out of a rule, a regex cannot.
"""

import json
import re
from datetime import date
from functools import lru_cache
from importlib import resources

import yaml

from campaign_agent.models import AdCopy, Brief, CampaignRequest, EmailDraft, Finding

URL = re.compile(r"https?://[^\s)>\"]+|www\.[^\s)>\"]+", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?1[ -.]?)?\(?\d{3}\)?[ -.]?\d{3}[ -.]?\d{4}(?!\d)")
PERCENT = re.compile(r"(\d{1,3})\s?%")
DOLLAR_OFF = re.compile(r"\$\s?(\d{1,4})\s*off", re.I)
CODE_LIKE = re.compile(r"\b[A-Z]{4,12}\d{1,3}\b|\b[A-Z]{6,12}\b")
SHORTENERS = ("bit.ly", "tinyurl", "t.co/", "goo.gl", "ow.ly")
DECEPTIVE_PREFIX = re.compile(r"^\s*(re|fwd?)\s*:", re.I)
NON_GSM = re.compile(r"[^\x20-\x7e\n]")


@lru_cache
def brand() -> dict:
    return yaml.safe_load(resources.files("campaign_agent").joinpath("brand.yaml").read_text())


@lru_cache
def promos() -> list[dict]:
    return json.loads(resources.files("campaign_agent").joinpath("promos.json").read_text())


@lru_cache
def audiences() -> dict[str, dict]:
    rows = json.loads(resources.files("campaign_agent").joinpath("audiences.json").read_text())
    return {r["name"]: r for r in rows}


def promo_for(code: str | None) -> dict | None:
    return next((p for p in promos() if p["code"] == code), None) if code else None


def _f(sev, code, asset, detail) -> Finding:
    return Finding(severity=sev, code=code, asset=asset, detail=detail)


def check_request(req: CampaignRequest) -> list[Finding]:
    out: list[Finding] = []
    aud = audiences().get(req.audience)
    if aud is None:
        return [_f("block", "unknown_audience", "request", f"audience {req.audience!r} does not exist")]
    if "email" in req.channels and aud["email_consented"] == 0:
        out.append(_f("block", "no_email_consent", "email", "audience has no email-consented contacts"))
    if "sms" in req.channels:
        if aud["sms_consented"] == 0:
            out.append(_f("block", "no_sms_consent", "sms", "audience has no SMS-consented contacts"))
        q = brand()["sms_quiet_hours"]
        if req.send_hour >= q["start"] or req.send_hour < q["end"]:
            out.append(_f("block", "sms_quiet_hours", "sms", f"send hour {req.send_hour} is inside quiet hours"))
    if req.promo_code:
        p = promo_for(req.promo_code)
        if p is None:
            out.append(_f("block", "unknown_promo", "request", f"promo {req.promo_code!r} is not in the promo table"))
        else:
            d = date.fromisoformat(req.send_date)
            if not (date.fromisoformat(p["start"]) <= d <= date.fromisoformat(p["end"])):
                out.append(_f("block", "promo_not_active", "request",
                              f"{p['code']} runs {p['start']} to {p['end']}, send date is {req.send_date}"))
    return out


def reach(req: CampaignRequest) -> dict[str, int]:
    a = audiences().get(req.audience)
    if not a:
        return {}
    return {c: a["email_consented"] if c == "email" else a["sms_consented"] if c == "sms" else a["total"] for c in req.channels}


def _common(asset: str, text: str, req: CampaignRequest) -> list[Finding]:
    b, out, low = brand(), [], text.lower()
    for w in b["banned_words"]:
        if w in low:
            out.append(_f("block", "banned_word", asset, f"contains banned phrase {w!r}"))
    if text.count("!") > b["max_exclamations"]:
        out.append(_f("warn", "too_many_exclamations", asset, f"more than {b['max_exclamations']} exclamation marks"))
    for kw in b["claim_keywords"]:
        if kw in low and not any(c in low for c in b["approved_claims"]):
            out.append(_f("block", "unapproved_claim", asset, f"claim {kw!r} is not in the approved-claims list"))
    if EMAIL.search(text) or PHONE.search(text):
        out.append(_f("block", "contact_info_in_copy", asset, "email address or phone number in copy"))
    for u in URL.findall(text):
        host = re.sub(r"^https?://|^www\.", "", u, flags=re.I).split("/")[0].lower()
        if any(s in u.lower() for s in SHORTENERS):
            out.append(_f("block", "url_shortener", asset, f"URL shortener {host}"))
        elif not host.endswith(b["domain"]):
            out.append(_f("block", "foreign_url", asset, f"link to {host} is not on {b['domain']}"))
    p = promo_for(req.promo_code)
    for m in PERCENT.finditer(text):
        if not (p and p["kind"] == "percent" and int(m.group(1)) == p["value"]):
            out.append(_f("block", "unapproved_discount", asset, f"{m.group(0)} does not match the active promo"))
    for m in DOLLAR_OFF.finditer(text):
        if not (p and p["kind"] == "amount" and int(m.group(1)) == p["value"]):
            out.append(_f("block", "unapproved_discount", asset, f"{m.group(0)} does not match the active promo"))
    if re.search(r"\bfree shipping\b", low) and not (p and p["kind"] == "free_shipping"):
        out.append(_f("block", "unapproved_free_shipping", asset, "free shipping is not part of this campaign's promo"))
    for tok in CODE_LIKE.findall(text):
        if tok in {"SMS", "STOP", "USA", "FAQ", "NEW"} or tok == (req.promo_code or ""):
            continue
        if tok.isalpha() and len(tok) < 6:
            continue
        if re.search(r"\d", tok) or tok.isupper() and len(tok) >= 6:
            out.append(_f("warn", "unknown_code_like_token", asset, f"{tok!r} looks like a promo code"))
    return out


def check_brief(b: Brief, req: CampaignRequest) -> list[Finding]:
    return _common("brief", " ".join([b.objective, b.key_message, b.offer, b.call_to_action]), req)


def email_text(e: EmailDraft) -> str:
    return " ".join([*e.subject_variants, e.preheader, e.headline, e.body, e.cta_text])


def check_email(e: EmailDraft, req: CampaignRequest) -> list[Finding]:
    out = _common("email", email_text(e), req)
    if not e.subject_variants:
        out.append(_f("block", "no_subject", "email", "no subject lines"))
    for s in e.subject_variants:
        if len(s) > 60:
            out.append(_f("block", "subject_too_long", "email", f"subject is {len(s)} chars (max 60)"))
        if DECEPTIVE_PREFIX.match(s):
            out.append(_f("block", "deceptive_subject", "email", "subject imitates a reply or forward"))
        if sum(1 for w in s.split() if len(w) > 2 and w.isupper()) > 1:
            out.append(_f("warn", "shouting_subject", "email", "more than one ALL-CAPS word"))
    if "unsubscribe" in e.body.lower():
        out.append(_f("block", "model_wrote_footer", "email", "the unsubscribe footer is added by the system, not the model"))
    return out


def compose_sms(message: str) -> str:
    return f"{brand()['brand']}: {message.strip()} {brand()['domain']}/s Reply STOP to opt out"


def check_sms(final_text: str, req: CampaignRequest) -> list[Finding]:
    out = _common("sms", final_text, req)
    n = len(final_text)
    if n > 160:
        out.append(_f("block", "sms_too_long", "sms", f"{n} characters (max 160 for one segment)"))
    if NON_GSM.search(final_text):
        out.append(_f("warn", "sms_non_gsm", "sms", "non-GSM characters split the message into shorter segments"))
    if not final_text.rstrip().endswith("Reply STOP to opt out"):
        out.append(_f("block", "sms_no_optout", "sms", "missing opt-out language"))
    return out


def check_ads(a: AdCopy, req: CampaignRequest) -> list[Finding]:
    out = _common("ads", " ".join([*a.headlines, *a.descriptions]), req)
    if len(a.headlines) < 3:
        out.append(_f("block", "too_few_headlines", "ads", "need at least 3 headlines"))
    if len(a.descriptions) < 2:
        out.append(_f("block", "too_few_descriptions", "ads", "need at least 2 descriptions"))
    for h in a.headlines:
        if len(h) > 30:
            out.append(_f("block", "headline_too_long", "ads", f"{h!r} is {len(h)} chars (max 30)"))
    for d in a.descriptions:
        if len(d) > 90:
            out.append(_f("block", "description_too_long", "ads", f"description is {len(d)} chars (max 90)"))
    return out


def email_footer() -> str:
    b = brand()
    return f"\n\n--\n{b['brand']} · {b['postal_address']}\nUnsubscribe: {{{{unsubscribe_url}}}}"
