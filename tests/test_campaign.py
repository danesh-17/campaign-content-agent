import json

import pytest

from campaign_agent import guardrails as g
from campaign_agent.agent import CampaignAgent
from campaign_agent.evals import GUARDRAIL_CASES, _codes, run_evals
from campaign_agent.models import CampaignRequest
from campaign_agent.reference import ReferenceLLM

REQ = dict(goal="spring", product_focus="linen shirts", audience="loyalty-gold", channels=["email", "sms", "ads"],
           promo_code="SPRING20", send_date="2026-03-10", send_hour=10)


@pytest.mark.parametrize("case", GUARDRAIL_CASES, ids=[c[0] for c in GUARDRAIL_CASES])
def test_guardrail_cases(case):
    name, kind, payload, req, expected = case
    got = set(_codes(kind, payload, req))
    assert set(expected) <= got if expected else not got


def test_repair_loop_fixes_flawed_first_draft(tmp_path):
    a = CampaignAgent(ReferenceLLM(flaw=True), tmp_path)
    p = a.run(CampaignRequest(**REQ))
    assert p.status == "pending_approval" and p.repairs == 3
    assert not [f for f in p.findings if f.severity == "block"]


def test_unfixable_output_goes_to_a_human(tmp_path):
    class AlwaysBad(ReferenceLLM):
        def __init__(self):
            super().__init__(flaw=True)

        def structured(self, schema, system, user):
            p = json.loads(user)
            p.pop("fix", None)
            return super().structured(schema, system, json.dumps(p))

    p = CampaignAgent(AlwaysBad(), tmp_path).run(CampaignRequest(**REQ))
    assert p.status == "needs_human" and any(f.code == "banned_word" for f in p.findings)
    with pytest.raises(PermissionError):
        CampaignAgent(AlwaysBad(), tmp_path).approve(p.id, "alice")


def test_footer_added_by_system(tmp_path):
    p = CampaignAgent(ReferenceLLM(), tmp_path).run(CampaignRequest(**REQ))
    assert "{{unsubscribe_url}}" in p.email.body and "100 Harbor Way" in p.email.body
    assert p.sms_text.endswith("Reply STOP to opt out") and len(p.sms_text) <= 160


def test_approval_rules(tmp_path):
    a = CampaignAgent(ReferenceLLM(), tmp_path)
    p = a.run(CampaignRequest(**REQ))
    with pytest.raises(PermissionError, match="not registered"):
        a.approve(p.id, "mallory")
    assert a.approve(p.id, "alice", "looks good").status == "approved"
    with pytest.raises(PermissionError):
        a.approve(p.id, "bob")  # already approved, not pending


def test_blocked_request_never_calls_the_model(tmp_path):
    class Boom(ReferenceLLM):
        def structured(self, *a):
            raise AssertionError("model must not be called")

    p = CampaignAgent(Boom(), tmp_path).run(CampaignRequest(**{**REQ, "audience": "new-subscribers", "channels": ["sms"]}))
    assert p.status == "needs_human" and p.findings[0].code == "no_sms_consent"


def test_audit_log_is_metadata_only(tmp_path):
    a = CampaignAgent(ReferenceLLM(), tmp_path)
    a.run(CampaignRequest(**REQ))
    text = (tmp_path / "audit.jsonl").read_text()
    assert "linen" not in text and "Reply STOP" not in text


def test_bad_package_id_rejected(tmp_path):
    with pytest.raises(ValueError):
        CampaignAgent(ReferenceLLM(), tmp_path).load("../../etc/passwd")


def test_llm_failure_fails_safe(tmp_path):
    from campaign_agent._kit.llm import LLMError

    class Down(ReferenceLLM):
        def structured(self, *a):
            raise LLMError("down")

    p = CampaignAgent(Down(), tmp_path).run(CampaignRequest(**REQ))
    assert p.status == "needs_human" and p.findings[-1].code == "llm_error"


def test_reach_counts_only_consented_contacts():
    r = g.reach(CampaignRequest(**{**REQ, "channels": ["email", "sms"]}))
    assert r == {"email": 1450, "sms": 1100}


def test_eval_gate_passes():
    res = run_evals()
    assert res["passed"], res["summary"]
