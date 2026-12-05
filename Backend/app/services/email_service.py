"""Brevo transactional email delivery for registration verification codes."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import get_settings
from app.core.exceptions import EmailDeliveryError

BREVO_TRANSACTIONAL_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


def send_verification_email(email: str, code: str) -> None:
    """Send the OTP through Brevo without logging provider or recipient secrets."""
    settings = get_settings()
    if not settings.brevo_api_key or not settings.brevo_sender_email:
        raise EmailDeliveryError(
            "Brevo email delivery is not configured. Set BREVO_API_KEY and BREVO_SENDER_EMAIL in Backend/.env."
        )

    body = {
        "sender": {
            "name": settings.brevo_sender_name,
            "email": settings.brevo_sender_email,
        },
        "to": [{"email": email}],
        "subject": "Verify your email address | Dentora",
        "htmlContent": (
            "<!doctype html><html><body style='margin:0;background:#f3f7f6;font-family:Arial,sans-serif;color:#173b3a'>"
            "<div style='max-width:560px;margin:32px auto;padding:32px;background:#fff;border-radius:18px'>"
            "<div style='font-size:13px;font-weight:700;letter-spacing:2px;color:#176b63'>DENTORA</div>"
            "<h1 style='font-size:24px;margin:20px 0 10px'>Verify your email address</h1>"
            "<p style='font-size:15px;line-height:1.6'>Enter this code to finish creating your Dentora account:</p>"
            f"<div style='margin:24px 0;padding:18px;text-align:center;border-radius:12px;background:#edf7f5;"
            f"font-size:34px;font-weight:700;letter-spacing:10px;color:#176b63'>{code}</div>"
            "<p style='font-size:14px;line-height:1.6'>This code expires in <strong>5 minutes</strong>.</p>"
            "<hr style='border:0;border-top:1px solid #e5ecea;margin:24px 0'>"
            "<p style='font-size:12px;line-height:1.6;color:#617471'>If you did not request this code, ignore this email. "
            "For your security, never share your verification code.</p></div></body></html>"
        ),
        "textContent": (
            f"Your Dentora verification code is {code}. It expires in 5 minutes. "
            "If you did not request this code, ignore this email. Never share this code."
        ),
    }
    request = Request(
        BREVO_TRANSACTIONAL_EMAIL_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": settings.brevo_api_key,
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status < 200 or response.status >= 300:
                raise EmailDeliveryError("Brevo could not accept the verification email. Please try again.")
    except HTTPError as exc:
        # Do not relay provider response bodies; they can contain identifying data.
        raise EmailDeliveryError("Brevo could not deliver the verification email. Check the sender setup and try again.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise EmailDeliveryError("Brevo email delivery timed out or is temporarily unavailable. Please try again.") from exc
