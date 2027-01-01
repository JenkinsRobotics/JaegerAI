# Google AI Ultra for individual users

**Status**  The public build ships with an empty client allowlist. Google controls eligibility and warns that using an unlisted application may permanently remove access to this feature. A successful OAuth redirect does not establish inference access. A personal Google login alone cannot enable it. Antigravity and Gemini CLI keep their own sign-in and routing.

## What a user would get after approval

In Settings → Providers → Accounts, an eligible subscriber would select Google AI Ultra, sign in from the Gateway computer, check the consent screen identifies Jaeger AI, then choose a plan model. Each Gateway profile owns one grant. Sign out locally removes the plan grant from that profile. To revoke access at Google, use [Google Account connections](https://myaccount.google.com/connections).

The [pilot rules](https://ai.dev/connect#plan-limits) describe one allowance shared by all participating third-party apps and models for that subscriber. Antigravity has separate limits. Check allowance requests a fresh balance without an inference. Discovery uses a positive reading for up to five minutes. Unknown balance never means unlimited. Jaeger records its own requests and tokens separately from that Google-wide reading.

When Google reports that the monthly allowance is exhausted, Jaeger stops the turn and hides Retry. The pause applies to all Ultra models on the same grant and survives restarts. Chat shows the reset in the Gateway computer’s time zone. Once the reset passes, you can send a new message. Jaeger never resends the stopped turn automatically.

If Google omits the reset or the 429 is ambiguous, Jaeger can check the allowance once without sending another prompt. If the balance is exhausted and there is no reset time, select **Settings → Providers → Accounts → Check allowance** to refresh it. A positive balance clears the pause. Temporary request limits still use bounded retries.

Prompts, supplied code, tool inputs and results can go to Google. Review [Google’s data terms](https://ai.dev/connect#data-handling) before sending code. Keep sensitive material off the personal plan. The current adapter supports text, streamed output and function calls. It does not provide image input or automatic upgrades to metered service.

## Diagnosing a successful sign-in followed by a 404

A saved Google login proves account identity. Jaeger marks Ultra chat as verified only after a Gemini response completes. **Check allowance** runs a separate request with no prompt, model, tools or billing fallback. A Google `Method not found.` response on that check leaves the login intact and the balance unknown. A prior confirmed monthly limit still applies. A successful chat remains usable if only the allowance method fails.

For an unverified connection with a missing allowance method, or a missing chat method, Jaeger marks the models unavailable in discovery. Confirm that Google enabled the specific Jaeger OAuth registration for the pilot. After Google confirms access, use **Check allowance** again. A fresh balance allows another manual chat test. Jaeger never replays an old prompt. Only the result category stays with the local grant. Provider error bodies and project identifiers are excluded.

## Account privacy and verification

Jaeger requests `openid`, `email`, `profile` and `https://www.googleapis.com/auth/generative-language.peruserquota`. Google may use its full userinfo scope URLs in the grant. The Gateway checks the Google signature, issuer, audience, expiration and login nonce before accepting a subject. The account name and verified email are displayed in owner Settings only. The model catalog does not include them. Profile pictures and raw ID tokens are discarded.

All sign-in, token exchange, refresh and quota checks use Jaeger’s own profile and Google endpoints. A refresh that races a newer login or sign-out cannot replace the newer state. Temporary network errors retain the grant, while a definitive invalid-grant response clears the matching login.

## Loopback registration

Desktop registrations use a random loopback port and the path `/oauth2callback`. A Web registration uses exactly `http://127.0.0.1:8080` at authorization and exchange. The listener serves `/` only on IPv4 loopback and fails if that port is busy. Neither the callback nor the client is supplied by the browser. Successful and declined returns redirect to a clean result address. Callback access logging is disabled.

An approved Desktop registration takes precedence over a leftover Web export unless the profile explicitly pins a Web test client. Remove the Web test pin when moving to an approved Desktop client and sign in with the new registration. Grants cannot be transferred between clients.

An isolated integration profile can pin its own Web registration separately from the release allowlist. The private `secrets/ultra_web.json` must contain a single `web` object with client ID, secret and only the registered redirect. The Gateway process must match `JAEGER_ULTRA_WEB_CLIENT_SHA256` to the SHA-256 digest of that client ID. This is a local test setting, never proof of Google approval. Keep it out of release configuration. The owner-only `credentials/ultra_plan.json` is created after token and identity verification. The adapter never reads another service’s registration or login.

## Release checklist for maintainers

1. Wait for Google to confirm partner eligibility and the exact Jaeger desktop client. Recheck current eligible models, scope, endpoints, renewal policy, consent branding and data handling against the approved partner contract.
2. Update the release allowlist in `jaeger_models/ultra_oauth.py` for that registration only. Supply the Desktop registration through the local profile at `secrets/ultra_desktop.json`. Use a private directory and owner-only file permissions. Keep the registration, grant, private key and any Google console exports outside source control.
3. Verify the system-browser flow with a personal test account on the Gateway machine. The owner-only command must start a one-use loopback listener and verify state and PKCE. The exchange must return the per-user quota scope. No Gmail, Drive or billing permissions should appear. Verify nonce retry and device-bound refresh against Google. The current seven-day ceiling is conservative pending partner confirmation.
4. Verify profile isolation, model discovery, a real streamed reply, an approved read-only tool round trip and the balance reported by Google. Confirm the independent Antigravity reading remains unchanged. Test expiry, quota exhaustion, denial, cancellation, sign-out, revoked access, and restart. Check that credentials never appear in settings, logs, support bundles or repository history.
5. Keep release activation blocked until live acceptance succeeds. To disable the route, remove the client from the approved build and restart the Gateway. Local sign-out and Google revocation remain distinct.

The monthly-limit tests in `packages/jaeger-gateway/tests/test_ultra_allowance.py` cover retry policy, chat events, restart behavior, account changes and reset timing. The local regression tests in `packages/jaeger-gateway/tests/test_ultra_plan.py` exercise real Gateway routes, loopback callbacks, signature verification, streaming fixtures and two separate allowance records. Google responses are synthetic. These tests cannot establish Google eligibility or validate a live partner contract.
