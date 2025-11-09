import os
import re
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from dotenv import load_dotenv
import httpx
import aiosmtplib
from email.message import EmailMessage
from ratelimit import limits, RateLimitException
from functools import wraps

# Load env
load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
GMAIL_USER = os.getenv("GMAIL_USER")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD")
RESEND_API_KEY = os.getenv("RESEND_API_KEY")
RESEND_SENDER = os.getenv("RESEND_SENDER")
FROM_NAME = os.getenv("FROM_NAME", "Sunil Ballani")
DEFAULT_RESUME_HIGHLIGHT = os.getenv("DEFAULT_RESUME_HIGHLIGHT",
                                     "Built B2B SaaS frontends with React/Next.js and Flask")
RATE_LIMIT = int(os.getenv("RATE_LIMIT", "30"))

if not OPENAI_API_KEY:
    raise RuntimeError("OPENAI_API_KEY must be set in environment")

app = FastAPI(title="Email Personalizer", version="1.0")

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-4o-mini"  # change if you'd like


# ---------------------------
# Pydantic models
# ---------------------------
class Lead(BaseModel):
    first_name: str = ""
    last_name: str = ""
    company_name: str = ""
    lead_title: str = ""
    email: EmailStr = None
    personalization_facts: str = ""
    resume_highlight: str = None
    extra_instructions: str = ""


class GenerateRequest(BaseModel):
    lead: Lead


class SendRequest(BaseModel):
    to: EmailStr
    subject: str
    body: str
    provider: str = Field("gmail", regex="^(gmail|resend)$")


class GenerateAndSendRequest(BaseModel):
    lead: Lead
    to: EmailStr = None
    provider: str = Field("gmail", regex="^(gmail|resend)$")


# ---------------------------
# Rate limit decorator (simple)
# ---------------------------
# Using ratelimit package: limits(calls, period)
def rate_limited(calls_per_minute: int):
    period = 60

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # The ratelimit decorator is synchronous; use its exception behavior only.
            @limits(calls=calls_per_minute, period=period)
            def inner_check():
                return True

            try:
                inner_check()
            except RateLimitException:
                raise HTTPException(status_code=429, detail="Too many requests, try later")
            return await func(*args, **kwargs)
        return wrapper
    return decorator


# ---------------------------
# Helpers: OpenAI call + parsing
# ---------------------------
async def call_openai_chat(messages, model=DEFAULT_MODEL, temperature=0.2, max_tokens=400, timeout=30):
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(OPENAI_CHAT_URL, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"OpenAI error: {resp.text}")
        return resp.json()


def parse_openai_output(text: str):
    # Expect "Subject: ..." on first line, else heuristics.
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() != ""]
    subject = ""
    body = ""

    subj_idx = None
    for i, ln in enumerate(lines):
        if re.match(r"^subject:", ln, flags=re.IGNORECASE):
            subj_idx = i
            break

    if subj_idx is not None:
        subject = re.sub(r"^subject:\s*", "", lines[subj_idx], flags=re.IGNORECASE).strip()
        body = "\n".join(lines[subj_idx + 1:]).strip()
    else:
        # fallback: first line short -> subject
        if lines and len(lines[0]) < 120 and len(lines) > 1:
            subject = lines[0]
            body = "\n".join(lines[1:])
        else:
            # attempt to extract first sentence as subject
            joined = " ".join(lines)
            first_sent = re.split(r'(?<=[.?!])\s', joined.strip())
            subject = first_sent[0][:120] if first_sent else "Quick note"
            body = joined

    subject = subject.strip()
    body = body.strip()
    return {"subject": subject, "body": body}


def build_prompts(lead: Lead):
    system_prompt = (
        "You are \"Sunil's Email Assistant\". Output only the email with the first line formatted exactly as:\n"
        "Subject: <subject line>\n\n"
        "Then a blank line, then the message body.\n"
        "Rules:\n"
        "- Tone: warm, confident, concise.\n"
        "- Body length: about 6-10 sentences, max ~180 words.\n"
        "- Mention company_name and use personalization_facts exactly if present.\n"
        "- Include one short resume highlight (resume_highlight).\n"
        "- End with a one-line CTA asking for a short chat or next steps.\n"
        "- Do not invent claims about Sunil's employment history."
    )

    resume_highlight = lead.resume_highlight or DEFAULT_RESUME_HIGHLIGHT
    user_content = (
        f"company_name: {lead.company_name}\n"
        f"lead_name: {lead.first_name}\n"
        f"lead_title: {lead.lead_title}\n"
        f"personalization_facts: {lead.personalization_facts}\n"
        f"resume_highlight: {resume_highlight}\n"
        f"extra_instructions: {lead.extra_instructions or 'Keep it brief, friendly, and focused on frontend/Next.js experience.'}\n\n"
        "Produce only the Subject line and email body."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content}
    ]
    return messages


# ---------------------------
# Send via providers
# ---------------------------
async def send_via_gmail(to: str, subject: str, body: str):
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        raise HTTPException(status_code=500, detail="GMAIL_USER and GMAIL_APP_PASSWORD must be set for Gmail sending")

    msg = EmailMessage()
    msg["From"] = f"{FROM_NAME} <{GMAIL_USER}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    # Use aiosmtplib to send
    try:
        smtp = aiosmtplib.SMTP(hostname="smtp.gmail.com", port=465, use_tls=True)
        await smtp.connect()
        await smtp.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        resp = await smtp.send_message(msg)
        await smtp.quit()
        # resp is a dict of recipients -> [(code, resp)]
        return {"provider": "gmail", "result": resp}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Gmail send error: {str(e)}")


async def send_via_resend(to: str, subject: str, body: str):
    if not RESEND_API_KEY or not RESEND_SENDER:
        raise HTTPException(status_code=500, detail="RESEND_API_KEY and RESEND_SENDER must be set for Resend sending")

    payload = {
        "from": RESEND_SENDER,
        "to": [to],
        "subject": subject,
        "text": body
    }
    headers = {"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"}
    async with httpx.AsyncClient() as client:
        r = await client.post("https://api.resend.com/emails", json=payload, headers=headers)
        if r.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"Resend error: {r.text}")
        return {"provider": "resend", "result": r.json()}


# ---------------------------
# Endpoints
# ---------------------------
@app.get("/healthz")
async def health():
    return {"ok": True, "ts": datetime.now(timezone.utc).isoformat()}


@app.post("/generate-email")
@rate_limited(RATE_LIMIT)
async def generate_email(payload: GenerateRequest):
    lead = payload.lead
    messages = build_prompts(lead)
    openai_resp = await call_openai_chat(messages)
    text = openai_resp.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
    parsed = parse_openai_output(text)
    resp = {
        "id": str(uuid.uuid4()),
        "subject": parsed["subject"],
        "body": parsed["body"],
        "raw_openai_response": openai_resp
    }
    return JSONResponse(resp)


@app.post("/send-email")
@rate_limited(RATE_LIMIT)
async def send_email(payload: SendRequest):
    to = payload.to
    subject = payload.subject
    body = payload.body
    provider = payload.provider

    # basic safety check: don't send empty subject/body
    if not subject.strip() or not body.strip():
        raise HTTPException(status_code=400, detail="subject and body must be non-empty")

    if provider == "resend":
        result = await send_via_resend(to, subject, body)
    else:
        result = await send_via_gmail(to, subject, body)
    return JSONResponse({"ok": True, "sent_at": datetime.now(timezone.utc).isoformat(), "provider_result": result})


@app.post("/generate-and-send")
@rate_limited(RATE_LIMIT)
async def generate_and_send(payload: GenerateAndSendRequest):
    lead = payload.lead
    to = payload.to or lead.email
    provider = payload.provider

    if not to:
        raise HTTPException(status_code=400, detail="Recipient email required either in body or lead.email")

    # generate
    messages = build_prompts(lead)
    openai_resp = await call_openai_chat(messages)
    text = openai_resp.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
    parsed = parse_openai_output(text)

    # quick sanity filter: if email contains 'I worked at X' but resume_highlight doesn't contain employer, add clarification
    if re.search(r"\bI (worked|worked as|used to work)\b", parsed["body"], flags=re.IGNORECASE) and not lead.resume_highlight:
        parsed["body"] += "\n\n(Quick note: happy to share links or references for specific roles if helpful.)"

    # send
    if provider == "resend":
        send_result = await send_via_resend(to, parsed["subject"], parsed["body"])
    else:
        send_result = await send_via_gmail(to, parsed["subject"], parsed["body"])

    resp = {
        "ok": True,
        "id": str(uuid.uuid4()),
        "subject": parsed["subject"],
        "body": parsed["body"],
        "send_result": send_result,
        "raw_openai_response": openai_resp
    }
    return JSONResponse(resp)


# ---------------------------
# Run with: uvicorn app:app --host 0.0.0.0 --port 8080
# ---------------------------
