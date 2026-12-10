"""Enumerations and small shared constants.

Every value here is fixed by the Night Watch problem statement; nothing in this
module may drift from the spec.
"""

from __future__ import annotations

# The 15 event types.
EVENT_TYPES: frozenset[str] = frozenset(
    {
        "ANALYST_VERDICT",
        "BENEFICIARY_ADD",
        "BILL_PAY",
        "CARD_TXN",
        "DEVICE_CHANGE",
        "LOGIN",
        "MFS_CASHOUT",
        "PASSWORD_RESET",
        "REMITTANCE_IN",
        "RULES_UPDATE",
        "SALARY_CREDIT",
        "SESSION_END",
        "SESSION_START",
        "SIM_SWAP",
        "TRANSFER",
    }
)

# Money-in events.
MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
# Money-out events.
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
# Every event that moves money.
MONEY = MONEY_IN | MONEY_OUT

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}

SEGMENTS = {
    "STUDENT",
    "SALARIED",
    "BUSINESS",
    "ELDERLY",
    "EXPAT_FAMILY",
    "GENERAL",
}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

FRAUD_REASONS = {
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
}
REASONS = FRAUD_REASONS | {"NONE"}


def ack_body() -> dict:
    """The canonical response body for a non-money event.

    A fresh dict (with fresh lists) on every call, so callers can mutate it.
    """
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }
