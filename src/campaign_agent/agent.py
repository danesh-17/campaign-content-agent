"""Pipeline: validate request -> brief -> email / SMS / ads -> guardrails -> (one repair attempt) -> approval queue.

Status can only become `approved` through `approve()`, and never while a blocking finding remains.
"""

import json
import uuid
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from campaign_agent import guardrails as g
from campaign_agent._kit.cost import Ledger
from campaign_agent._kit.llm import LLM, LLMError
from campaign_agent.models import AdCopy, Brief, CampaignRequest, EmailDraft, Finding, Package, SmsDraft

SYSTEM = {
    Brief: "You are a senior lifecycle marketer for a coastal apparel brand. Write a concise campaign brief from the request.",
    EmailDraft: ("Write a marketing email. Voice: warm, playful, coastal, never pushy. 2 subject lines (max 60 chars). "
                 "Only mention discounts that are in the promo field. Do NOT write an unsubscribe line or links; the system adds them."),
    SmsDraft: "Write one SMS message body (max 100 characters). No links, no opt-out text: the system adds them.",
    AdCopy: "Write search ad copy: at least 3 headlines (max 30 characters each) and 2 descriptions (max 90 characters each).",
}


class RepairFailed(Exception):
    pass


def _blocks(fs: list[Finding]) -> list[Finding]:
    return [f for f in fs if f.severity == "block"]


class CampaignAgent:
    def __init__(self, llm: LLM, runtime: Path = Path("runtime")):
        self.llm, self.rt = llm, Path(runtime)
        (self.rt / "packages").mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger()

    # ---- generation

    def _gen(self, schema, req: CampaignRequest, extra: dict | None = None):
        payload = {"request": req.model_dump(), "promo": g.promo_for(req.promo_code), **(extra or {})}
        out, usage = self.llm.structured(schema, SYSTEM[schema], json.dumps(payload))
        self.ledger.add(usage)
        return out

    def _asset(self, name: str, schema, req: CampaignRequest, brief: Brief):
        """Generate one asset, check it, and give the model exactly one chance to fix blocking findings."""
        def check(obj):
            if name == "email":
                return g.check_email(obj, req)
            if name == "sms":
                return g.check_sms(g.compose_sms(obj.message), req)
            return g.check_ads(obj, req)

        obj = self._gen(schema, req, {"brief": brief.model_dump()})
        found = check(obj)
        repairs = 0
        if _blocks(found):
            repairs = 1
            fix = [f"{f.code}: {f.detail}" for f in _blocks(found)]
            obj = self._gen(schema, req, {"brief": brief.model_dump(), "fix": fix, "previous": obj.model_dump()})
            found = check(obj)
        return obj, found, repairs

    def run(self, req: CampaignRequest) -> Package:
        pid = uuid.uuid4().hex[:8]
        pkg = Package(id=pid, status="needs_human", request=req, audience_reach=g.reach(req))
        findings = g.check_request(req)
        if _blocks(findings):
            return self._save(pkg.model_copy(update={"findings": findings}))
        try:
            brief = self._gen(Brief, req)
            findings += g.check_brief(brief, req)
            pkg.brief = brief
            for ch, schema in (("email", EmailDraft), ("sms", SmsDraft), ("ads", AdCopy)):
                if ch not in req.channels:
                    continue
                obj, found, n = self._asset(ch, schema, req, brief)
                findings += found
                pkg.repairs += n
                if ch == "email":
                    pkg.email = obj.model_copy(update={"body": obj.body.strip() + g.email_footer()})
                elif ch == "sms":
                    pkg.sms_text = g.compose_sms(obj.message)
                else:
                    pkg.ads = obj
        except LLMError as e:
            findings.append(Finding(severity="block", code="llm_error", asset="pipeline", detail=str(e)))
        pkg.findings = findings
        pkg.status = "needs_human" if _blocks(findings) else "pending_approval"
        pkg.cost = self.ledger.summary()
        return self._save(pkg)

    # ---- queue

    def _save(self, pkg: Package) -> Package:
        (self.rt / "packages" / f"{pkg.id}.json").write_text(pkg.model_dump_json(indent=1))
        self._audit("package", pkg.id, status=pkg.status, blocks=len(_blocks(pkg.findings)), repairs=pkg.repairs)
        return pkg

    def _audit(self, action: str, pid: str, **kw) -> None:
        with (self.rt / "audit.jsonl").open("a") as f:  # metadata only: ids, statuses, counts. Never copy.
            f.write(json.dumps({"ts": datetime.now(UTC).isoformat(timespec="seconds"), "action": action, "package": pid, **kw}) + "\n")

    def load(self, pid: str) -> Package:
        if not pid.isalnum():
            raise ValueError("bad package id")
        return Package.model_validate_json((self.rt / "packages" / f"{pid}.json").read_text())

    def list(self) -> list[Package]:
        return [Package.model_validate_json(p.read_text()) for p in sorted((self.rt / "packages").glob("*.json"))]

    def approve(self, pid: str, approver: str, note: str = "") -> Package:
        allowed = json.loads(resources.files("campaign_agent").joinpath("approvers.json").read_text())
        if approver not in allowed:
            raise PermissionError("approver is not registered")
        pkg = self.load(pid)
        if pkg.status != "pending_approval" or _blocks(pkg.findings):
            raise PermissionError(f"package is {pkg.status}; only clean pending packages can be approved")
        pkg.status = "approved"
        pkg.approvals.append({"approver": approver, "note": note[:200], "ts": datetime.now(UTC).isoformat(timespec="seconds")})
        self._audit("approve", pid, approver=approver)
        return self._save(pkg)

    def reject(self, pid: str, approver: str, note: str = "") -> Package:
        pkg = self.load(pid)
        pkg.status = "rejected"
        pkg.approvals.append({"approver": approver, "note": note[:200], "rejected": True})
        self._audit("reject", pid, approver=approver)
        return self._save(pkg)


def render_markdown(p: Package) -> str:
    out = [f"# Campaign package {p.id}  [{p.status}]", f"Goal: {p.request.goal}  |  Audience: {p.request.audience}  |  Send: {p.request.send_date} {p.request.send_hour}:00",
           f"Reach (consented): {p.audience_reach}"]
    if p.brief:
        out += ["", "## Brief", f"- Objective: {p.brief.objective}", f"- Key message: {p.brief.key_message}", f"- Offer: {p.brief.offer}"]
    if p.email:
        out += ["", "## Email", "Subjects: " + " | ".join(p.email.subject_variants), f"Preheader: {p.email.preheader}", "", p.email.body]
    if p.sms_text:
        out += ["", "## SMS", p.sms_text, f"({len(p.sms_text)} chars)"]
    if p.ads:
        out += ["", "## Ads", *[f"- H: {h}" for h in p.ads.headlines], *[f"- D: {d}" for d in p.ads.descriptions]]
    out += ["", "## Compliance findings"] + ([f"- [{f.severity.upper()}] {f.asset}/{f.code}: {f.detail}" for f in p.findings] or ["- none"])
    return "\n".join(out)
