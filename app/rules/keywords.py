"""The keyword catalogue.

Every keyword a rule may read, transcribed from the Rule Language PDF (§1.5
built-in facts, §2 keyword table). The `description` of each keyword is the
PDF's meaning text, copied word for word, because it is fed to the LLM
compiler's system prompt later.

Three kinds:
  "event"    - a field of the current event, by dotted path (`event.amount`)
  "builtin"  - a fact the engine computes (`account.balance`, `txn.hour`, ...)
  "feature"  - a history-derived feature (`f.out_count_10m`)

The `{N}` templates of the PDF's keyword table are EXPANDED here, so
`f.failed_logins_{20,30,45,60}m` exists as four concrete keywords.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Keyword:
    """One entry of the keyword table."""

    name: str  # e.g. "f.out_count_10m", "counterparty.is_new", "event.amount"
    kind: str  # "event" | "builtin" | "feature"
    type: str  # "int" | "bool" | "str" | "date" | "any"
    description: str  # verbatim meaning from the Rule Language PDF §2


# --------------------------------------------------------------------------
# event fields (PDF §2 "Event fields")
# --------------------------------------------------------------------------

_EVENT_KEYWORDS = [
    Keyword("event.type", "event", "str",
            "The event type, one of the event types above."),
    Keyword("event.amount", "event", "int",
            "The amount in whole Taka (money events)."),
    Keyword("event.account_id", "event", "str",
            "The customer's own account at the bank (money events)."),
    Keyword("event.customer.id", "event", "str",
            "The customer."),
    Keyword("event.customer.segment", "event", "str",
            "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, "
            "EXPAT_FAMILY or GENERAL."),
    Keyword("event.customer.age_band", "event", "str",
            "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+."),
    Keyword("event.customer.account_age_days", "event", "int",
            "Days since the customer's account was opened."),
    Keyword("event.customer.last_active_days", "event", "int",
            "Days since the customer was last active before tonight."),
    Keyword("event.customer.avg_monthly_out", "event", "int",
            "The customer's average monthly outgoing amount in Taka."),
    Keyword("event.customer.home_geo", "event", "str",
            "The customer's usual city or district."),
    Keyword("event.geo", "event", "str",
            "Where this event was made (transfer, MFS cash-out, login)."),
    Keyword("event.device_id", "event", "str",
            "The device used (transfer, login, password reset)."),
    Keyword("event.rail", "event", "str",
            "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL."),
    Keyword("event.memo", "event", "str",
            "Free text the customer wrote on a transfer or MFS cash-out; "
            "may be absent or null."),
    Keyword("event.counterparty.account_id", "event", "str",
            "The payee's account (transfer)."),
    Keyword("event.counterparty.bank", "event", "str",
            "The payee's bank (transfer)."),
    Keyword("event.counterparty.name", "event", "str",
            "The payee's name (transfer)."),
    Keyword("event.counterparty.first_seen", "event", "date",
            "The date this customer first paid this payee, or null if never "
            "(transfer)."),
    Keyword("event.agent_id", "event", "str",
            "The MFS agent who paid the cash out."),
    Keyword("event.card_id", "event", "str",
            "The card used (card payment)."),
    Keyword("event.merchant.id", "event", "str",
            "The merchant (card payment)."),
    Keyword("event.merchant.category", "event", "str",
            "What the merchant sells, e.g. GROCERY (card payment)."),
    Keyword("event.merchant.country", "event", "str",
            "The merchant's country, e.g. BD (card payment)."),
    Keyword("event.entry_mode", "event", "str",
            "How the card was used: ONLINE or POS."),
    Keyword("event.biller_category", "event", "str",
            "What kind of bill, e.g. ELECTRICITY (bill payment)."),
    Keyword("event.source", "event", "str",
            "Who paid the salary (salary credit)."),
    Keyword("event.source_country", "event", "str",
            "Where the remittance came from (incoming remittance)."),
    Keyword("event.success", "event", "bool",
            "Whether the login worked (login)."),
    Keyword("event.old_device_id", "event", "str",
            "The device before the change (device change)."),
    Keyword("event.new_device_id", "event", "str",
            "The device after the change (device change)."),
    Keyword("event.method", "event", "str",
            "How the password was reset, e.g. SMS_OTP or CALL_CENTER "
            "(password reset)."),
    Keyword("event.beneficiary.account_id", "event", "str",
            "The account saved as a payee (beneficiary add)."),
    Keyword("event.beneficiary.bank", "event", "str",
            "The saved payee's bank (beneficiary add)."),
    Keyword("event.beneficiary.name", "event", "str",
            "The saved payee's name (beneficiary add)."),
    Keyword("event.ref_seq", "event", "int",
            "The seq of the earlier event the verdict is about (analyst verdict)."),
    Keyword("event.verdict", "event", "str",
            "FRAUD or LEGIT (analyst verdict)."),
]


# --------------------------------------------------------------------------
# built-in facts (PDF §2 "Built-in facts")
# --------------------------------------------------------------------------

_BUILTIN_KEYWORDS = [
    Keyword("account.balance", "builtin", "int",
            "What the customer could still spend from account_id just before "
            "this event. Money-out events only."),
    Keyword("txn.hour", "builtin", "int",
            "The hour a clock in Dhaka showed when the event happened, 0-23. "
            "Money-out events only."),
    Keyword("txn.geo_is_home", "builtin", "bool",
            "Whether geo is exactly customer.home_geo. Money-out events that "
            "carry a geo; missing on the others."),
    Keyword("txn.amount_pct_of_monthly_avg", "builtin", "int",
            "floor(amount x 100 / max(1, avg_monthly_out)). Money-out events "
            "only."),
    Keyword("counterparty.is_new", "builtin", "bool",
            "Whether this is a transfer to a payee this customer has never "
            "paid before: first_seen is null. Transfers only; missing on every "
            "other event."),
    Keyword("counterparty.first_seen_days", "builtin", "int",
            "How many days ago, counted on a calendar in Dhaka, the customer "
            "first paid this payee. Missing if first_seen is null. Transfers "
            "only."),
    Keyword("counterparty.confirmed_fraud", "builtin", "bool",
            "Whether the bank's analysts have confirmed this payee as a fraud "
            "ster (a FRAUD verdict on an earlier transfer to it). Transfers "
            "only."),
    Keyword("counterparty.mins_since_beneficiary_add", "builtin", "int",
            "Full minutes that had passed, when this event happened, since this "
            "customer last added this payee as a beneficiary "
            "(beneficiary.account_id equal to counterparty.account_id). "
            "Missing if never. Transfers only."),
]


# --------------------------------------------------------------------------
# features (PDF §2 "Features")
# --------------------------------------------------------------------------

_OUT4 = "transfers, MFS cash-outs, card payments or bill payments"
_WINDOW = "whose time is in the {w} minutes before this event (both ends of " \
          "the window included)"


def _count_desc(types: str, key: str, window: int, current_counts: bool,
                empty: str = "0 if none.") -> str:
    """Build the PDF's standard feature description."""
    tail = "The current event also counts if it qualifies." if current_counts \
        else "The current event does not count."
    return (f"Number of earlier {types} of the same {key}, "
            f"{_WINDOW.format(w=window)}. {tail} {empty}")


def _distinct_desc(types: str, value: str, key: str, window: int,
                    current_counts: bool) -> str:
    tail = "The current event also counts if it qualifies." if current_counts \
        else "The current event does not count."
    return (f"Number of different values of {value} (values of different types "
            f"differ) among the earlier {types} of the same {key}, "
            f"{_WINDOW.format(w=window)}. {tail} 0 if none.")


def _max_desc(types: str, key: str, window: int, current_counts: bool) -> str:
    tail = "The current event also counts if it qualifies." if current_counts \
        else "The current event does not count."
    return (f"Largest event.amount among the earlier {types} of the same {key}, "
            f"{_WINDOW.format(w=window)}. {tail} Missing if none.")


def _sum_desc(types: str, key: str, window: int, current_counts: bool,
              extra: str = "") -> str:
    tail = "The current event also counts if it qualifies." if current_counts \
        else "The current event does not count."
    skip = "events without event.amount are skipped. " if not extra else ""
    return (f"Sum of event.amount over the earlier {types} of the same {key}, "
            f"{_WINDOW.format(w=window)}; {skip}{tail} 0 if none.")


def _since_desc(types: str, key: str, qualifier: str = "") -> str:
    return (f"Whole minutes, rounded down, from the latest earlier event among "
            f"the {types} of the same {key} to this event. {qualifier}"
            f"Missing if there is none.")


_FEATURE_KEYWORDS: list[Keyword] = [
    # --- MFS cash-out ---
    Keyword("f.agents_90m", "feature", "int",
            "Number of different values of event.agent_id (values of different "
            "types differ) among the earlier MFS cash-outs of the same account "
            "(account_id), whose time is in the 90 minutes before this event "
            "(both ends of the window included). The current event also counts "
            "if it qualifies. 0 if none."),
    Keyword("f.cash_count_60m", "feature", "int",
            _count_desc("MFS cash-outs", "customer (customer.id)", 60, False)),
    Keyword("f.cash_max_45m", "feature", "int",
            _max_desc("MFS cash-outs", "account (account_id)", 45, False)),
    Keyword("f.cashouts_10m", "feature", "int",
            _count_desc("MFS cash-outs", "account (account_id)", 10, False)),

    # --- bill payment ---
    Keyword("f.bills_20m", "feature", "int",
            _count_desc("bill payments", "account (account_id)", 20, False)),

    # --- card payments ---
    Keyword("f.card_30m", "feature", "int",
            _count_desc("card payments", "card (card_id)", 30, False)),
    Keyword("f.card_cnt_5m", "feature", "int",
            _count_desc("card payments", "card (card_id)", 5, False)),
    Keyword("f.card_count_10m", "feature", "int",
            _count_desc("card payments", "card (card_id)", 10, False)),
    Keyword("f.card_txn_15m", "feature", "int",
            _count_desc("card payments", "card (card_id)", 15, False)),
    Keyword("f.card_max_120m", "feature", "int",
            _max_desc("card payments", "card (card_id)", 120, True)),
    Keyword("f.card_max_30m", "feature", "int",
            _max_desc("card payments", "card (card_id)", 30, False)),
    Keyword("f.small_card_10m", "feature", "int",
            "Number of earlier card payments of the same card (card_id) whose "
            "event.amount is at most 100, whose time is in the 10 minutes "
            "before this event (both ends of the window included). The current "
            "event does not count. 0 if none."),

    # --- transfers, keyed by payee account ---
    Keyword("f.cp_senders_30m", "feature", "int",
            _distinct_desc("transfers", "event.account_id",
                            "payee account (counterparty.account_id)", 30, True)),
    Keyword("f.payers_60m", "feature", "int",
            _distinct_desc("transfers", "event.account_id",
                            "payee account (counterparty.account_id)", 60, False)),
    Keyword("f.senders_15m", "feature", "int",
            _distinct_desc("transfers", "event.account_id",
                            "payee account (counterparty.account_id)", 15, True)),
    Keyword("f.senders_to_cp_60m", "feature", "int",
            _distinct_desc("transfers", "event.account_id",
                            "payee account (counterparty.account_id)", 60, True)),

    # --- transfers and logins, keyed by customer ---
    Keyword("f.cust_amt_60m", "feature", "int",
            _sum_desc("transfers or logins", "customer (customer.id)", 60, False)),

    # --- device-keyed features ---
    Keyword("f.dev_big_60m", "feature", "int",
            "Number of earlier transfers or MFS cash-outs of the same device "
            "(device_id) whose event.amount is at least 10000, whose time is in "
            "the 60 minutes before this event (both ends of the window "
            "included). The current event does not count. 0 if none."),
    Keyword("f.dev_fail_30m", "feature", "int",
            "Number of earlier logins of the same device (device_id) whose "
            "event.success equals false, whose time is in the 30 minutes before "
            "this event (both ends of the window included). The current event "
            "does not count. 0 if none."),
    Keyword("f.dev_people_60m", "feature", "int",
            _distinct_desc("logins or transfers", "event.customer.id",
                            "device (device_id)", 60, False)),
    Keyword("f.devices_60m", "feature", "int",
            _distinct_desc("logins", "event.device_id",
                            "customer (customer.id)", 60, False)),

    # --- failed logins ---
    Keyword("f.failed_25m", "feature", "int",
            "Number of earlier logins of the same customer (customer.id) whose "
            "event.success equals false, whose time is in the 25 minutes before "
            "this event (both ends of the window included). The current event "
            "does not count. 0 if none."),
    Keyword("f.failed_logins_20m", "feature", "int",
            _count_desc("logins whose event.success equals false",
                        "customer (customer.id)", 20, False)),
    Keyword("f.failed_logins_30m", "feature", "int",
            _count_desc("logins whose event.success equals false",
                        "customer (customer.id)", 30, False)),
    Keyword("f.failed_logins_45m", "feature", "int",
            _count_desc("logins whose event.success equals false",
                        "customer (customer.id)", 45, False)),
    Keyword("f.failed_logins_60m", "feature", "int",
            _count_desc("logins whose event.success equals false",
                        "customer (customer.id)", 60, False)),

    # --- outgoing counts / sums ---
    Keyword("f.out_cnt_60m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 60, False)),
    Keyword("f.out_count_10m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 10, False)),
    Keyword("f.out_count_15m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 15, False)),
    Keyword("f.out_count_20m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 20, False)),
    Keyword("f.out_count_25m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 25, False)),
    Keyword("f.out_count_30m", "feature", "int",
            _count_desc(_OUT4, "account (account_id)", 30, False)),
    Keyword("f.out_sum_15m", "feature", "int",
            _sum_desc(_OUT4, "account (account_id)", 15, False)),
    Keyword("f.out_sum_30m", "feature", "int",
            _sum_desc(_OUT4, "account (account_id)", 30, False)),
    Keyword("f.out_sum_60m", "feature", "int",
            _sum_desc(_OUT4, "account (account_id)", 60, False)),
    Keyword("f.out_sum_90m", "feature", "int",
            _sum_desc(_OUT4, "account (account_id)", 90, False)),
    Keyword("f.out_sum_30m_inc", "feature", "int",
            _sum_desc(_OUT4, "account (account_id)", 30, True)),
    Keyword("f.out_new_sum_90m", "feature", "int",
            "Sum of event.amount over the earlier transfers of the same account "
            "(account_id) whose event.counterparty.first_seen is missing or "
            "null, whose time is in the 90 minutes before this event (both ends "
            "of the window included); events without event.amount are skipped. "
            "The current event does not count. 0 if none."),
    Keyword("f.tr_max_60m", "feature", "int",
            _max_desc("transfers", "account (account_id)", 60, False)),

    # --- "latest earlier event" features ---
    Keyword("f.last_memo", "feature", "str",
            "The event.memo of the latest earlier event among the transfers of "
            "the same account (account_id). Missing if there is none, or if "
            "that event has no event.memo."),
    Keyword("f.last_out_memo", "feature", "str",
            "The event.memo of the latest earlier event among the transfers or "
            "MFS cash-outs of the same account (account_id). Missing if there "
            "is none, or if that event has no event.memo."),
    Keyword("f.last_reset_method", "feature", "str",
            "The event.method of the latest earlier event among the password "
            "resets of the same customer (customer.id). Missing if there is "
            "none, or if that event has no event.method."),
    Keyword("f.new_device", "feature", "str",
            "The event.new_device_id of the latest earlier event among the "
            "device changes of the same customer (customer.id). Missing if "
            "there is none, or if that event has no event.new_device_id."),
    Keyword("f.mins_since_device_change", "feature", "int",
            _since_desc("device changes", "customer (customer.id)")),
    Keyword("f.mins_since_fail", "feature", "int",
            _since_desc("logins", "customer (customer.id)",
                        "whose event.success equals false ")),
    Keyword("f.mins_since_login", "feature", "int",
            _since_desc("logins", "customer (customer.id)",
                        "whose event.success equals true ")),
    Keyword("f.mins_since_out", "feature", "int",
            _since_desc(_OUT4, "account (account_id)")),
    Keyword("f.mins_since_reset", "feature", "int",
            _since_desc("password resets", "customer (customer.id)")),
    Keyword("f.mins_since_sim_swap", "feature", "int",
            _since_desc("SIM swaps", "customer (customer.id)")),
]


KEYWORDS: dict[str, Keyword] = {}
for _kw in _EVENT_KEYWORDS + _BUILTIN_KEYWORDS + _FEATURE_KEYWORDS:
    KEYWORDS[_kw.name] = _kw


def is_known(name: str) -> bool:
    """Whether `name` is a keyword of the table."""
    return name in KEYWORDS


# --------------------------------------------------------------------------
# outcome words (PDF §2 "Outcome words")
# --------------------------------------------------------------------------

#: decision -> the words a rule may say for it
DECISION_WORDS: dict[str, list[str]] = {
    "APPROVE": ["approve"],
    "HOLD": ["hold"],
    "DECLINE": ["decline"],
}

#: reason code -> the words a rule may say for it
REASON_WORDS: dict[str, list[str]] = {
    "ACCOUNT_TAKEOVER": ["account takeover"],
    "MULE_ACTIVITY": ["mule activity"],
    "SOCIAL_ENGINEERING_SCAM": ["social engineering scam"],
    "CARD_TESTING": ["card testing"],
    "DORMANT_REACTIVATION": ["dormant reactivation"],
    "NONE": ["no fraud reason"],
}

#: the phrases that set freeze / stop
FREEZE_WORDS: list[str] = ["freeze the account"]
STOP_WORDS: list[str] = ["don't check any further rules"]
CONTINUE_WORDS: list[str] = ["keep checking the rest"]

#: everything a rule's outcome part may say
OUTCOME_WORDS: dict[str, list[str]] = {
    "decision": [w for words in DECISION_WORDS.values() for w in words],
    "reason": [w for words in REASON_WORDS.values() for w in words],
    "freeze": FREEZE_WORDS,
    "stop": STOP_WORDS,
    "continue": CONTINUE_WORDS,
}
