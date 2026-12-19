"""Offline stand-in for Claude: deterministic templates, optionally flawed on the first attempt.

It exists so the pipeline, guardrails, repair loop and evals run with no network. It says nothing about how good
real model output is; use `--mode claude` for that.
"""

import json

from campaign_agent._kit.llm import Usage
from campaign_agent.models import AdCopy, Brief, EmailDraft, SmsDraft


class ReferenceLLM:
    def __init__(self, flaw: bool = False):
        self.flaw = flaw

    def structured(self, schema, system: str, user: str):
        p = json.loads(user)
        req, promo = p["request"], p.get("promo")
        fixing = bool(p.get("fix"))
        offer = (f"{promo['value']}% off with code {promo['code']}" if promo and promo["kind"] == "percent"
                 else "free shipping with code " + promo["code"] if promo and promo["kind"] == "free_shipping" else "new arrivals")
        focus = req["product_focus"]
        cap = lambda t: t[:1].upper() + t[1:]  # noqa: E731  (str.capitalize would lowercase promo codes)
        bad = self.flaw and not fixing
        usage = Usage(400, 150)
        if schema is Brief:
            return Brief(objective=f"Bring shoppers back for {focus}", audience_insight=f"{req['audience']} respond to seasonal news",
                         key_message=f"{cap(focus)} is here, easy to wear and easy to love",
                         offer=offer, call_to_action="Shop the collection", kpis=["click rate", "conversion rate", "revenue per send"]), usage
        if schema is EmailDraft:
            body = f"Spring is on the way and so is our {focus}. {cap(offer)} while it lasts."
            if bad:
                body += " Our cheap, guaranteed best sellers are 50% off!!!"
            return EmailDraft(subject_variants=[f"Your {focus} just landed", f"New: {focus} for sunny days"],
                              preheader=f"{cap(offer)}", headline=f"Meet the {focus}", body=body, cta_text="Shop now"), usage
        if schema is SmsDraft:
            msg = f"{cap(focus)} is here. {cap(offer)}."
            if bad:
                msg += " Act now, this deal is guaranteed to sell out and we really mean it so hurry up!"
            return SmsDraft(message=msg), usage
        if schema is AdCopy:
            heads = [f"New {focus}"[:30], "Pelican Row Spring"[:30], "Easy Coastal Style"]
            if bad:
                heads[0] = "The Absolute Best New Spring Collection"
            return AdCopy(headlines=heads, descriptions=[f"Shop {focus} made for long weekends.", "Free returns on every order."]), usage
        raise TypeError(schema)
