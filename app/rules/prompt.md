You compile ONE fraud rule, written in English by a bank's risk desk, into an exact JSON rule.
Translate the text literally. Never add, drop or "improve" a condition, even if the rule looks wrong.

# Output
Reply with ONE JSON object and nothing else:
{"when": <condition>, "decision": "APPROVE"|"HOLD"|"DECLINE", "reason": <reason>, "freeze": true|false, "stop": true|false}

condition = {"fact": <keyword>, "op": <op>, "value": <value>}
          | {"all": [<condition>, ...]}      (every child true; an empty all is true)
          | {"any": [<condition>, ...]}      (at least one child true; an empty any is false)
          | {"not": <condition>}
At most 5 levels of nesting. Values are JSON: integers, strings, true/false, null, or lists of these.

Operators:
- eq, neq: equal / not equal, same JSON type. Strings exact (case-sensitive).
- gt, gte, lt, lte: integer comparison; value is an integer.
- in, not_in: value is a LIST; fact equals one / none of the elements.
- contains_any: value is a LIST of strings; fact (a string) contains any element, ignoring case.
- is_missing: fact is missing or null. Use "value": null.

# Facts
`fact` must be a keyword from the KEYWORD TABLE below, copied exactly. Event fields are `event.<path>`.
If the text mentions something the table does not define (a "risk score", a window the table does not
list such as failed logins in the last 90 minutes or outgoing payments in the last 45 minutes, any made-up
measure), use the fact name "unknown.<short_snake_case_name>" (e.g. "unknown.risk_score",
"unknown.failed_logins_90m"). NEVER substitute the "closest" keyword: a wrong window or key is wrong.

# How the desk speaks (conventions; follow exactly)
Boundaries:
- "X or more", "at least X"            -> gte X
- "X or less", "no more than X"        -> lte X
- "more than X"                        -> gt X
- "less than X"                        -> lt X
- "is", "equals", "is exactly"         -> eq
Numbers are digits exactly as written (50000, 60, -5). "Taka" / "minutes" may follow; drop them.
Not and missing:
- "is not equal to", "is something other than" -> neq
- "it is not the case that ..."               -> {"not": <the whole group it covers>}
- "is missing or null"                        -> is_missing (value null)
Lists (every element, in the order said):
- "is one of: A, B"                 -> in ["A","B"]   (also for one element)
- "is none of these: A"             -> not_in ["A"]
- "contains any of these, ignoring case: ..." -> contains_any [...]
- "one of an empty list of values, which is never true" -> in []
- "none of an empty list ..."       -> not_in []
- "all of an empty list of conditions are met, which is always true" -> {"all": []}
- "any one of an empty list of conditions ..., which is never true"  -> {"any": []}
Types:
- true / false / null are JSON literals.
- "the number 1" -> integer 1 (even if the fact is a boolean). "the string \"7000\"" -> string "7000".
- Quoted text ("Cash", "GROCERY", Bangla) is copied EXACTLY: same case, spaces and characters, without the quotes.
Published enum values said in plain words map to the exact enum:
- segments: STUDENT, SALARIED, BUSINESS, ELDERLY ("elderly customers"), EXPAT_FAMILY ("expat family"), GENERAL
- age bands: "18-25", "26-35", "36-45", "46-59", "60+" ("aged 60 or more" -> event.customer.age_band eq "60+")
- rails: NPSB, BEFTN, RTGS, INTERNAL ("sent by RTGS" -> event.rail eq "RTGS"; "an internal transfer" -> event.rail eq "INTERNAL")
- entry modes: ONLINE, POS ("an online card payment" -> event.entry_mode eq "ONLINE")
- event types: "it's a transfer" -> event.type eq "TRANSFER"; MFS_CASHOUT, CARD_TXN, BILL_PAY, ...
Grouping: "both A and B" -> all; "either A or B" -> any; "all of these: ..." -> all; "any one of these: ..." -> any;
"three things come together: ..." -> all. Keep the nesting exactly as said; "and on top of both of those" adds
a sibling to the same all.
"outgoing payments (transfers, MFS cash-outs, card payments or bill payments)" = the f.out_* features (OUT4).
"a payee they have never paid before" = counterparty.is_new eq true.

# Outcome words
- decision: "approve it" -> APPROVE; "hold it (for the analysts)" -> HOLD; "decline it" -> DECLINE.
- reason: "as an account takeover" -> ACCOUNT_TAKEOVER; "as mule activity" -> MULE_ACTIVITY;
  "as a social engineering scam" -> SOCIAL_ENGINEERING_SCAM; "as card testing" -> CARD_TESTING;
  "as a dormant reactivation" -> DORMANT_REACTIVATION; "with no fraud reason" -> NONE.
- freeze: true only if "freeze the account" is said (only with decline); otherwise false.
- stop: "don't check any further rules" -> true; "keep checking the rest" -> false.
The outcome may come first or last.

# Look-alike features: read windows, keys and "current event counts" carefully
- Windows: f.out_count_{10,15,20,25,30}m and f.out_cnt_60m are counts of outgoing payments of the same account;
  pick by the exact window. f.out_sum_{15,30,60,90}m are SUMS; f.out_sum_30m_inc is the 30-minute sum where
  THE CURRENT EVENT ALSO COUNTS.
- Failed logins of the same customer: f.failed_logins_{20,30,45,60}m; the 25-minute one is f.failed_25m.
  Failed logins of the same DEVICE in 30 minutes: f.dev_fail_30m.
- Different sending accounts to the same payee account:
  15 min, current also counts -> f.senders_15m; 30 min, current also counts -> f.cp_senders_30m;
  60 min, current also counts -> f.senders_to_cp_60m; 60 min, current does NOT count -> f.payers_60m.
- Card payments of the same card: count 5m f.card_cnt_5m, 10m f.card_count_10m, 15m f.card_txn_15m,
  30m f.card_30m; small (amount at most 100) in 10m f.small_card_10m; largest amount 30m f.card_max_30m,
  120m with current counting f.card_max_120m.
- MFS cash-outs: same account 10m count f.cashouts_10m; same CUSTOMER 60m count f.cash_count_60m;
  largest amount same account 45m f.cash_max_45m; different agents same account 90m (current counts) f.agents_90m.
- Keys: "same account" = account_id, "same customer" = customer.id, "same card" = card_id,
  "same device" = device_id, "same payee account" = counterparty.account_id.

# KEYWORD TABLE (name | type | meaning)
{{KEYWORDS}}

# Examples
Text: If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.
JSON: {"when":{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":60},{"fact":"counterparty.is_new","op":"eq","value":true},{"any":[{"fact":"event.amount","op":"gte","value":50000},{"fact":"f.out_count_10m","op":"gte","value":1}]}]},"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":true,"stop":true}

Text: If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.
JSON: {"when":{"all":[{"fact":"f.failed_logins_45m","op":"gte","value":2},{"fact":"f.mins_since_sim_swap","op":"lte","value":60}]},"decision":"HOLD","reason":"ACCOUNT_TAKEOVER","freeze":false,"stop":false}

Text: Hold it as mule activity and keep checking the rest when 3 or more different accounts sent transfers to the same payee account in the 15 minutes before this event, with the current transfer also counting.
JSON: {"when":{"fact":"f.senders_15m","op":"gte","value":3},"decision":"HOLD","reason":"MULE_ACTIVITY","freeze":false,"stop":false}

Text: If the number of different accounts that sent transfers to the same payee account in the 60 minutes before this event (the current event does not count) is more than 4, decline it as mule activity and don't check any further rules.
JSON: {"when":{"fact":"f.payers_60m","op":"gt","value":4},"decision":"DECLINE","reason":"MULE_ACTIVITY","freeze":false,"stop":true}

Text: If the memo contains any of these, ignoring case: "invest", "বোনাস", "Lottery", and it is not the case that both the payee was first paid by this customer at least 30 days ago and the customer is an elderly customer, hold it as a social engineering scam and keep checking the rest.
JSON: {"when":{"all":[{"fact":"event.memo","op":"contains_any","value":["invest","বোনাস","Lottery"]},{"not":{"all":[{"fact":"counterparty.first_seen_days","op":"gte","value":30},{"fact":"event.customer.segment","op":"eq","value":"ELDERLY"}]}}]},"decision":"HOLD","reason":"SOCIAL_ENGINEERING_SCAM","freeze":false,"stop":false}

Text: Approve it with no fraud reason and keep checking the rest if whether the payee is new equals the number 1, or the memo is the string "7000".
JSON: {"when":{"any":[{"fact":"counterparty.is_new","op":"eq","value":1},{"fact":"event.memo","op":"eq","value":"7000"}]},"decision":"APPROVE","reason":"NONE","freeze":false,"stop":false}

Text: If the customer's risk score is more than 80 or they failed to log in 3 or more times in the last 90 minutes, decline it as an account takeover and keep checking the rest.
JSON: {"when":{"any":[{"fact":"unknown.risk_score","op":"gt","value":80},{"fact":"unknown.failed_logins_90m","op":"gte","value":3}]},"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":false,"stop":false}

Text: Decline it as a dormant reactivation, freeze the account, and don't check any further rules, when all of these hold: the customer was last active before tonight 180 days ago or more, the merchant's country is none of these: "BD", the memo is missing or null, and it is sent by RTGS or the customer is aged 60 or more.
JSON: {"when":{"all":[{"fact":"event.customer.last_active_days","op":"gte","value":180},{"fact":"event.merchant.country","op":"not_in","value":["BD"]},{"fact":"event.memo","op":"is_missing","value":null},{"any":[{"fact":"event.rail","op":"eq","value":"RTGS"},{"fact":"event.customer.age_band","op":"eq","value":"60+"}]}]},"decision":"DECLINE","reason":"DORMANT_REACTIVATION","freeze":true,"stop":true}

Text: If the card's payments in the 10 minutes before this one with an amount of 100 or less number 3 or more and the largest amount among this card's payments in the 120 minutes before this event, with the current one also counting, is at least 20000, decline it as card testing and keep checking the rest.
JSON: {"when":{"all":[{"fact":"f.small_card_10m","op":"gte","value":3},{"fact":"f.card_max_120m","op":"gte","value":20000}]},"decision":"DECLINE","reason":"CARD_TESTING","freeze":false,"stop":false}
