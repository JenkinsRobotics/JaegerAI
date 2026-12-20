# Subscription qualification · 0.0.9

**Qualifying plans today — zero.** Any one subscription can satisfy the gate. Apply identical criteria. Choose based on verified customer behavior, consent and the user's selection. List only plans that pass on the signed build.

| Connection | Current evidence | Remaining work |
|---|---|---|
| ChatGPT plan | Experimental Gateway connector. Local tests substitute an account, catalog and model responses. The callback, tool challenge, usage and cooldown paths run in tests. | Verify eligible sign-in, consent, JWT validation, refresh, disconnect, streaming, namespace tool execution, plan billing and limits on a clean account. |
| Claude, Gemini, Grok or another subscription | No qualifying receipt. A provider in the catalog, CLI login or key is insufficient. | Confirm an authorized integration and execute the same tests before listing the plan. |
| Metered API or cloud model service | Separate optional payment path. | Keep separate from the subscription promise. Verify explicit opt-in, prices, independent limits and no implicit conversion before any budget claim. |
| Local oMLX | Optional. Local inference does not require a plan reservation. | Verify installed models and capabilities per Mac. Never count as the qualifying subscription. |

## Required evidence per plan

- Clean test account, eligible plan and region, OS, app build, connector version and public integration reference.
- Initial sign-in and denied consent, expiry, renewal, invalid token, revoke, reconnect and clean removal. Record redacted results only.
- Model discovery, retained default after restart, streamed chat, genuine tool output, approval, denial, corrected context and persisted file. Match trace IDs and usage counters with the provider.
- Known and unknown reset time, outage and concurrent retries. Compare the provider's billing page before and after. No hidden API charges. Distinguish requests and estimated token use from remaining provider allowance.
- Mac and iPhone evidence on both networks with that same account. Date the sign-off and document any excluded features.

The first connector follows the [OpenAI sign-in reference](https://developers.openai.com/siwc/token-sharing-open-source/sign-in), [inference reference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) and [preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations). Recheck these before qualification.
