<p align="center">
  <img src="docs/banner.svg" alt="Campaign Content Agent" width="100%"/>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="python"/>
  <img src="https://img.shields.io/badge/Claude-structured%20output-D97757?style=for-the-badge" alt="claude"/>
  <img src="https://img.shields.io/badge/guardrails-deterministic-2ea44f?style=for-the-badge" alt="guardrails"/>
  <img src="https://img.shields.io/badge/human-in%20the%20loop-ff6b6b?style=for-the-badge" alt="hitl"/>
  <img src="https://img.shields.io/badge/data-100%25%20synthetic-f9c74f?style=for-the-badge&labelColor=555" alt="synthetic"/>
</p>

<h3 align="center">✍️ Write the campaign &nbsp;→&nbsp; 🛡️ Check the rules &nbsp;→&nbsp; 🔁 Fix what fails &nbsp;→&nbsp; ✅ A human approves</h3>

---

## 🌊 What is this?

Marketers lose days turning a one-line goal into a brief, an email, an SMS and ad copy, then lose more time in legal and
brand review. This agent does the first draft **and the first review**, so people only look at work that already meets the rules.

> 🧪 **All data is fictional.** "Pelican Row" is an invented apparel brand. Customers, audiences and promotions are synthetic.

| 🎁 You give it | 🎯 You get back |
|---|---|
| A goal, a product focus, an audience, channels, a promo code, a send date | 📋 A campaign brief |
| | 📧 Email: 2 subject lines, preheader, body, compliant footer |
| | 💬 SMS: one segment, brand prefix, link and opt-out added by the system |
| | 🔎 Search ads: headlines (≤30 chars) and descriptions (≤90 chars) |
| | 🚦 A compliance report and an approval queue entry |

## 🧭 How it works

```mermaid
flowchart LR
    A([🎯 Campaign request]) --> B{🛡️ Request checks<br/>consent · promo window<br/>quiet hours}
    B -- blocked --> H[🙋 Needs a human<br/>model never called]
    B -- ok --> C[📋 Brief]
    C --> D[📧 Email] & E[💬 SMS] & F[🔎 Ads]
    D & E & F --> G{🛡️ Guardrails}
    G -- blocking findings --> R[🔁 One repair attempt<br/>findings sent back]
    R --> G2{🛡️ Re-check}
    G2 -- still blocked --> H
    G -- clean --> Q[📥 Approval queue]
    G2 -- clean --> Q
    Q --> P([✅ Human approves])
    classDef good fill:#d8f3dc,stroke:#2d6a4f,color:#1b4332;
    classDef bad fill:#ffe3e3,stroke:#d00000,color:#7f1d1d;
    classDef mid fill:#fff3bf,stroke:#f08c00,color:#5f3b00;
    class Q,P good
    class H bad
    class R mid
```

## 🛡️ The guardrails (plain code, not prompts)

A prompt can be talked out of a rule. A regex cannot. Every one of these is a deterministic check with a test.

| | Rule | Why it matters |
|---|---|---|
| 🚫 | Banned phrases ("cheap", "guaranteed", "act now"…) | Brand voice |
| 💸 | Any `%` or `$ off` must equal the active promo; "free shipping" only if the promo is a shipping promo | No invented discounts |
| 📅 | Promo must exist and be active on the send date | Expired offers cost money |
| 🌿 | "Sustainable", "organic", "recycled"… need an approved claim | Green-claim regulation risk |
| 📨 | Contacts only if consented per channel; the system reports consented reach | Consent |
| 🌙 | SMS never inside quiet hours (21:00–08:00 recipient time) | Telephone rules |
| 📏 | Subject ≤ 60, SMS ≤ 160, headlines ≤ 30, descriptions ≤ 90 | Platform limits |
| 🧾 | Unsubscribe footer and postal address added **by the system**; if the model writes its own, it is blocked | CAN-SPAM style requirements |
| 🔗 | Only links on the brand domain; shorteners blocked | Phishing look-alikes |
| 📞 | No phone numbers or emails in copy | PII leakage |
| 🙅 | Deceptive subjects (`RE:`, `FWD:`) | Honest subject lines |

## 🚀 Try it in 60 seconds

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

campaign-content-agent run examples/spring_launch.json     # offline reference model, no API key
campaign-content-agent list
campaign-content-agent approve <id> --as alice --note "ok"
campaign-content-agent eval                                 # guardrail + pipeline evals
pytest -q
```

Live Claude: `cp .env.example .env`, add your key, then `campaign-content-agent run examples/spring_launch.json --mode claude`.

<details>
<summary>🎬 <b>Real output</b> (reference model, flawed first draft, then repaired)</summary>

```text
# Campaign package 5e86b1c9  [pending_approval]
Goal: Spring linen launch  |  Audience: loyalty-gold  |  Send: 2026-03-10 10:00
Reach (consented): {'email': 1450, 'sms': 1100, 'ads': 1500}

## SMS
Pelican Row: Linen shirts is here. 20% off with code SPRING20. pelicanrow.example/s Reply STOP to opt out
(105 chars)

## Compliance findings
- none
repairs: 3
```

And a blocked request (audience has no SMS consent). The model is never called:

```text
# Campaign package 17c454fa  [needs_human]
## Compliance findings
- [BLOCK] sms/no_sms_consent: audience has no SMS-consented contacts
```
</details>

## 📊 Evals

`campaign-content-agent eval` runs two suites:

| Suite | What it proves | Result |
|---|---|---|
| 🧪 **Guardrail suite** (26 cases: 21 bad, 5 clean) | Every bad asset trips the right rule; clean copy passes | recall **1.00**, false positives **0** |
| 🔄 **Pipeline suite** (5 requests, flawed first drafts) | Repair loop works; consent, promo and quiet-hour gates stop the run; blocked packages cannot be approved | **5 / 5** |

> ⚠️ **Honest note:** the pipeline suite uses an offline reference model that writes template copy. It proves the
> machinery, not that Claude writes great copy. Run `eval --mode claude` for that, and tune thresholds on your own data.

## 🗂️ Project map

```
src/campaign_agent/
├── guardrails.py   🛡️ every rule above
├── agent.py        🔁 pipeline, repair loop, approval queue, audit log (metadata only)
├── models.py       📐 typed request, drafts, findings
├── reference.py    🧪 offline model for tests and demos
├── evals.py        📊 guardrail + pipeline suites
├── brand.yaml      🎨 voice, banned words, approved claims
├── promos.json     🏷️ promo windows
└── audiences.json  👥 consented audience sizes
```

## 🔐 Safety and privacy

- 🧾 The audit log stores ids, statuses and counts only, never copy or contact data.
- 🔑 `.env` is git-ignored. Never commit keys.
- 🧑‍⚖️ A package becomes `approved` only through a named human, and never while a blocking finding exists.
- 💲 Cost figures use **placeholder** prices.

## 🛣️ Make it yours

Swap `brand.yaml`, `promos.json` and `audiences.json` for real sources (CRM, CDP, promo calendar). Connect the approval
queue to your email/SMS platform's draft API. Keep the guardrails, they are the product.

<p align="center">Made with ☕ and 🌊 · MIT License</p>
