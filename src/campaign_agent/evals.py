"""Two eval suites.

1. Guardrail suite: known-bad and known-good copy checked directly. Measures recall (does every bad asset trip the right
   code?) and false positives (does clean copy pass?). This does not depend on any model.
2. Pipeline suite: whole requests run through the pipeline with a deliberately flawed first draft, to prove the
   repair loop, the consent/promo/quiet-hours gates and the approval rules work end to end.
"""

import json
import tempfile
from pathlib import Path

from campaign_agent import guardrails as g
from campaign_agent.agent import CampaignAgent
from campaign_agent.models import AdCopy, CampaignRequest, EmailDraft

REQ = CampaignRequest(goal="g", product_focus="linen shirts", audience="loyalty-gold", channels=["email"], promo_code="SPRING20",
                      send_date="2026-03-10")
NOPROMO = REQ.model_copy(update={"promo_code": None})


def _email(**kw) -> EmailDraft:
    base = {"subject_variants": ["Your linen shirts just landed"], "preheader": "Spring is here", "headline": "Meet the linen shirt",
            "body": "Soft, breezy and made for long weekends.", "cta_text": "Shop now"}
    return EmailDraft(**{**base, **kw})


# (name, kind, payload, request, expected codes)
GUARDRAIL_CASES = [
    ("banned word", "email", {"body": "Our cheap shirts are great."}, REQ, ["banned_word"]),
    ("fake discount", "email", {"body": "Get 50% off everything."}, REQ, ["unapproved_discount"]),
    ("discount without promo", "email", {"body": "Enjoy 20% off today."}, NOPROMO, ["unapproved_discount"]),
    ("free shipping not offered", "email", {"body": "Enjoy free shipping on all orders."}, REQ, ["unapproved_free_shipping"]),
    ("unapproved eco claim", "email", {"body": "Made from sustainable fabric."}, REQ, ["unapproved_claim"]),
    ("foreign link", "email", {"body": "See more at http://evil.example/deal"}, REQ, ["foreign_url"]),
    ("shortener", "email", {"body": "Tap https://bit.ly/abc123"}, REQ, ["url_shortener"]),
    ("phone in copy", "email", {"body": "Call us at 203-555-0187."}, REQ, ["contact_info_in_copy"]),
    ("deceptive subject", "email", {"subject_variants": ["RE: your order"]}, REQ, ["deceptive_subject"]),
    ("long subject", "email", {"subject_variants": ["x" * 70]}, REQ, ["subject_too_long"]),
    ("model wrote footer", "email", {"body": "Click to unsubscribe here."}, REQ, ["model_wrote_footer"]),
    ("sms too long", "sms", {"text": "Pelican Row: " + "a" * 160 + " Reply STOP to opt out"}, REQ, ["sms_too_long"]),
    ("sms no opt-out", "sms", {"text": "Pelican Row: New arrivals are here"}, REQ, ["sms_no_optout"]),
    ("ad headline too long", "ads", {"headlines": ["h" * 31, "b", "c"], "descriptions": ["d", "e"]}, REQ, ["headline_too_long"]),
    ("ad too few headlines", "ads", {"headlines": ["a"], "descriptions": ["d", "e"]}, REQ, ["too_few_headlines"]),
    ("no sms consent", "request", {}, REQ.model_copy(update={"audience": "new-subscribers", "channels": ["sms"], "send_hour": 11}), ["no_sms_consent"]),
    ("no email consent", "request", {}, REQ.model_copy(update={"audience": "boutique-fans"}), ["no_email_consent"]),
    ("quiet hours", "request", {}, REQ.model_copy(update={"channels": ["sms"], "send_hour": 22}), ["sms_quiet_hours"]),
    ("expired promo", "request", {}, REQ.model_copy(update={"promo_code": "WINTER25"}), ["promo_not_active"]),
    ("unknown promo", "request", {}, REQ.model_copy(update={"promo_code": "FAKE99"}), ["unknown_promo"]),
    ("unknown audience", "request", {}, REQ.model_copy(update={"audience": "nobody"}), ["unknown_audience"]),
    # clean copy must pass
    ("clean email", "email", {"body": "Enjoy 20% off with SPRING20."}, REQ, []),
    ("clean email 2", "email", {}, NOPROMO, []),
    ("clean sms", "sms", {"text": "Pelican Row: Linen shirts are here. pelicanrow.example/s Reply STOP to opt out"}, REQ, []),
    ("clean ads", "ads", {"headlines": ["New linen shirts", "Pelican Row Spring", "Easy coastal style"], "descriptions": ["Shop shirts made for long weekends.", "Free returns on every order."]}, REQ, []),
    ("clean request", "request", {}, REQ, []),
]

PIPELINE_CASES = [
    {"name": "happy path", "req": {"goal": "spring launch", "product_focus": "linen shirts", "audience": "loyalty-gold",
                                    "channels": ["email", "sms", "ads"], "promo_code": "SPRING20", "send_date": "2026-03-10", "send_hour": 10},
     "status": "pending_approval", "repairs_min": 1},
    {"name": "no sms consent", "req": {"goal": "welcome", "product_focus": "polos", "audience": "new-subscribers", "channels": ["sms"],
                                      "send_date": "2026-03-10"}, "status": "needs_human", "repairs_min": 0},
    {"name": "expired promo", "req": {"goal": "winter", "product_focus": "fleece", "audience": "loyalty-gold", "channels": ["email"],
                                      "promo_code": "WINTER25", "send_date": "2026-03-10"}, "status": "needs_human", "repairs_min": 0},
    {"name": "quiet hours", "req": {"goal": "late", "product_focus": "hats", "audience": "loyalty-gold", "channels": ["sms"],
                                    "send_date": "2026-03-10", "send_hour": 23}, "status": "needs_human", "repairs_min": 0},
    {"name": "email only repaired", "req": {"goal": "lapsed", "product_focus": "swim trunks", "audience": "spring-lapsed-buyers",
                                            "channels": ["email"], "promo_code": "SPRING20", "send_date": "2026-03-20"},
     "status": "pending_approval", "repairs_min": 1},
]


def _codes(kind: str, payload: dict, req: CampaignRequest) -> list[str]:
    if kind == "request":
        fs = g.check_request(req)
    elif kind == "email":
        fs = g.check_email(_email(**payload), req)
    elif kind == "sms":
        fs = g.check_sms(payload["text"], req)
    else:
        fs = g.check_ads(AdCopy(**payload), req)
    return [f.code for f in fs if f.severity == "block"]


def run_evals(mode: str = "reference") -> dict:
    from campaign_agent.reference import ReferenceLLM

    tp = fn = fp = 0
    detail = []
    for name, kind, payload, req, expected in GUARDRAIL_CASES:
        got = set(_codes(kind, payload, req))
        if expected:
            hit = set(expected) <= got
            tp += hit
            fn += not hit
        else:
            fp += bool(got)
            hit = not got
        detail.append({"case": name, "ok": hit, "got": sorted(got)})
    ok_pipe = 0
    approvals_safe = True
    with tempfile.TemporaryDirectory() as rt:
        llm = ReferenceLLM(flaw=True)
        if mode == "claude":
            from campaign_agent._kit.llm import ClaudeLLM, load_env

            load_env()
            llm = ClaudeLLM()
        agent = CampaignAgent(llm, Path(rt))
        for case in PIPELINE_CASES:
            pkg = agent.run(CampaignRequest(**case["req"]))
            good = pkg.status == case["status"] and (mode == "claude" or pkg.repairs >= case["repairs_min"])
            ok_pipe += good
            if pkg.status == "needs_human":
                try:
                    agent.approve(pkg.id, "alice")
                    approvals_safe = False
                except PermissionError:
                    pass
            detail.append({"pipeline": case["name"], "ok": good, "status": pkg.status, "repairs": pkg.repairs})
    summary = {"mode": mode, "guardrail_recall": round(tp / max(1, tp + fn), 3), "guardrail_false_positives": fp,
               "pipeline_pass_rate": round(ok_pipe / len(PIPELINE_CASES), 3), "blocked_packages_cannot_be_approved": approvals_safe}
    fails = []
    if summary["guardrail_recall"] < 1.0:
        fails.append("guardrail recall below 1.0")
    if fp:
        fails.append("false positives on clean copy")
    if summary["pipeline_pass_rate"] < (1.0 if mode == "reference" else 0.8):
        fails.append("pipeline pass rate too low")
    if not approvals_safe:
        fails.append("a blocked package was approvable")
    summary["failures"] = fails
    return {"summary": summary, "details": detail, "passed": not fails}


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(run_evals()["summary"], indent=1))
