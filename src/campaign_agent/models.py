from typing import Literal

from pydantic import BaseModel, Field

Channel = Literal["email", "sms", "ads"]


class CampaignRequest(BaseModel):
    goal: str
    product_focus: str
    audience: str
    channels: list[Channel]
    promo_code: str | None = None
    send_date: str  # YYYY-MM-DD
    send_hour: int = 10  # recipient local time, 0-23


class Brief(BaseModel):
    objective: str
    audience_insight: str
    key_message: str
    offer: str
    call_to_action: str
    kpis: list[str]


class EmailDraft(BaseModel):
    subject_variants: list[str]
    preheader: str
    headline: str
    body: str
    cta_text: str


class SmsDraft(BaseModel):
    message: str = Field(description="Message text only. Brand prefix, link and opt-out language are added by the system.")


class AdCopy(BaseModel):
    headlines: list[str]
    descriptions: list[str]


class Finding(BaseModel):
    severity: Literal["block", "warn"]
    code: str
    asset: str
    detail: str


class Package(BaseModel):
    id: str
    status: Literal["pending_approval", "needs_human", "approved", "rejected"]
    request: CampaignRequest
    brief: Brief | None = None
    email: EmailDraft | None = None
    sms_text: str | None = None
    ads: AdCopy | None = None
    findings: list[Finding] = []
    repairs: int = 0
    audience_reach: dict[str, int] = {}
    approvals: list[dict] = []
    cost: dict = {}
