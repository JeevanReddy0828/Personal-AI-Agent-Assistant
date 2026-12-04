"""`sms ...` - real text messages and login codes, sent through Surge after a card.

`message whatsapp|telegram` only opens a share link for the user to send; this is the
other half: a text that actually leaves the laptop. Three forms share the tool:

- `sms <number> :: <text>`   a notification or any message, to one E.164 number
- `sms code <number>`        a six-digit one-time code (OTP) for a phone-verification step
- `sms verify <code>`        the code the user read back, checked against that verification

The official SDK (`surge-sdk`, imported as `surge`) is an optional extra, so a machine
without it gets a failure with the install hint instead of a crash at import. The key comes
from `SURGE_API_KEY`; a text also names the account it is sent from (`SURGE_ACCOUNT_ID`),
while a code is sent from Surge's own numbers and needs no account. Nothing is sent until
the approval gate says yes, and a denied card sends nothing.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

API_KEY_ENV = "SURGE_API_KEY"
ACCOUNT_ID_ENV = "SURGE_ACCOUNT_ID"
INSTALL_HINT = 'pip install "laptop-agent[surge]"'
# Ten SMS segments; longer than any notification this app sends.
MAX_TEXT = 1600

# E.164, the only shape Surge accepts: a plus, a country code, 7-15 digits.
_E164 = re.compile(r"^\+[1-9]\d{6,14}$")


class SurgeNotConfigured(RuntimeError):
    """The SDK is missing or the key/account is not set: a setup problem, not a send error."""


def surge_client() -> Any:
    """Build the Surge client from the environment, the way the SDK documents it.

    An injectable backend: the tests hand the tool a fake client, so the send path runs
    offline.
    """
    key = (os.environ.get(API_KEY_ENV) or "").strip()
    if not key:
        raise SurgeNotConfigured(
            f"Set {API_KEY_ENV} to a Surge API key first (Surge dashboard > API Keys)."
        )
    try:
        from surge import Surge      # optional extra: surge-sdk
    except ImportError as exc:
        raise SurgeNotConfigured(f"The Surge SDK is not installed: {INSTALL_HINT}.") from exc
    return Surge(api_key=key)


def _account_id() -> str:
    account = (os.environ.get(ACCOUNT_ID_ENV) or "").strip()
    if not account:
        raise SurgeNotConfigured(
            f"Set {ACCOUNT_ID_ENV} to the account ID shown at the top of the Surge dashboard."
        )
    return account


def phone_number(raw: str) -> str:
    """The E.164 form of a number people write with spaces, dashes or brackets."""
    cleaned = re.sub(r"[\s().-]", "", (raw or "").strip())
    return cleaned if _E164.fullmatch(cleaned) else ""


def _detail(exc: BaseException) -> str:
    """The API's own sentence when it sent one, else the exception's."""
    error = getattr(exc, "error", None)
    message = getattr(error, "message", None)
    return str(message or exc).strip()


class SurgeSMSTool:
    def __init__(self, approval_gate: ApprovalGate, client_factory: Callable[[], Any] | None = None) -> None:
        self._gate = approval_gate
        self._client_factory = client_factory or surge_client
        # number -> verification id, so `sms verify <code>` knows what to check.
        self._pending: dict[str, str] = {}

    def send(self, to: str, body: str) -> ToolResult:
        """A text message. Asks first: it leaves the laptop and costs a segment."""
        number = phone_number(to)
        if not number:
            return ToolResult.failure(
                "Surge needs the number in E.164 form, starting with + and the country code: "
                "sms +18015551234 :: your table is ready."
            )
        body = (body or "").strip()
        if not body:
            return ToolResult.failure("What should the text say?")
        if len(body) > MAX_TEXT:
            return ToolResult.failure(f"That text is over {MAX_TEXT:,} characters; shorten it first.")
        client, refused = self._ready()
        if refused is not None:
            return refused
        self._gate.require(ApprovalRequest(
            action=f"Send a text to {number} through Surge",
            risk=RiskLevel.HIGH,
            reason="The message leaves this laptop to a phone through Surge.",
            preview=body,
        ))
        try:
            message = client.messages.create(account_id=_account_id(), to=number, body=body)
        except SurgeNotConfigured as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:                      # network, auth, opted out, demo limit
            record_failure("surge_sms.send", exc, to=number)
            return ToolResult.failure(f"Surge couldn't send that text: {_detail(exc)}")
        message_id = str(getattr(message, "id", "") or "")
        status = str(getattr(message, "status", "") or "")
        return ToolResult.success(
            f"Sent a text to {number} through Surge" + (f" ({message_id})" if message_id else "") + ".",
            message_id=message_id, status=status, to=number,
        )

    def start_verification(self, to: str) -> ToolResult:
        """Send a one-time code, for a sign-in or a new phone number step."""
        number = phone_number(to)
        if not number:
            return ToolResult.failure(
                "Surge needs the number in E.164 form, starting with + and the country code: "
                "sms code +18015551234."
            )
        client, refused = self._ready()
        if refused is not None:
            return refused
        self._gate.require(ApprovalRequest(
            action=f"Send a login code to {number} through Surge",
            risk=RiskLevel.HIGH,
            reason="Surge sends a one-time code to that phone; it leaves this laptop.",
        ))
        try:
            verification = client.verifications.create(phone_number=number)
        except Exception as exc:                      # network, auth, rate limited, opted out
            record_failure("surge_sms.start_verification", exc, to=number)
            return ToolResult.failure(f"Surge couldn't send a code to {number}: {_detail(exc)}")
        verification_id = str(getattr(verification, "id", "") or "")
        if verification_id:
            self._pending[number] = verification_id
        return ToolResult.success(
            f"Sent a six-digit code to {number}. Read it back with `sms verify <code>`.",
            verification_id=verification_id, to=number,
            status=str(getattr(verification, "status", "") or ""),
        )

    def check_verification(self, code: str, to: str = "") -> ToolResult:
        """Check the code the user read back. A check is a read: no card, and no send."""
        code = (code or "").strip()
        if not re.fullmatch(r"\d{6}", code):
            return ToolResult.failure("The code is the six digits Surge sent: sms verify 123456.")
        number = phone_number(to) if to else ""
        if number:
            verification_id = self._pending.get(number, "")
        elif len(self._pending) == 1:
            number, verification_id = next(iter(self._pending.items()))
        else:
            verification_id = ""
        if not verification_id:
            return ToolResult.failure(
                "I don't have a code waiting. Ask for one first: sms code +18015551234."
            )
        client, refused = self._ready()
        if refused is not None:
            return refused
        self._gate.require(ApprovalRequest(
            action=f"Check the Surge code for {number}",
            risk=RiskLevel.MEDIUM,
            reason="Checks one code with Surge; nothing is sent.",
        ))
        try:
            check = client.verifications.check(verification_id, code=code)
        except Exception as exc:                      # network, auth, a 409/422 from Surge
            record_failure("surge_sms.check_verification", exc, to=number)
            return ToolResult.failure(f"Surge couldn't check that code: {_detail(exc)}")
        result = str(getattr(check, "result", "") or "")
        if result in {"ok", "already_verified"}:
            self._pending.pop(number, None)
            return ToolResult.success(f"{number} is verified.", result=result, to=number)
        reason = {
            "incorrect": "That code is not right.",
            "expired": "That code has expired; ask for a new one with `sms code <number>`.",
            "exhausted": "Too many wrong attempts; ask for a new code with `sms code <number>`.",
        }.get(result, f"Surge answered {result or 'nothing'}.")
        return ToolResult.failure(reason, result=result, to=number)

    def _ready(self) -> tuple[Any, ToolResult | None]:
        """(the client, a failure when setup is incomplete), before a card is shown."""
        try:
            return self._client_factory(), None
        except SurgeNotConfigured as exc:
            return None, ToolResult.failure(str(exc))
        except Exception as exc:
            record_failure("surge_sms.client", exc)
            return None, ToolResult.failure(f"Couldn't set up Surge: {_detail(exc)}")
