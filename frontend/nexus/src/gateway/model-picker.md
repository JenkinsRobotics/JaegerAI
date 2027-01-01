# Nexus model selection

The chat menu, agent defaults, teammate editor and room locks use the same chat catalog. Route IDs include the connection. Equal display names across providers are distinct. A successful live check sends one short prompt to the exact candidate. It never applies the selection.

Chat selection calls PUT /v1/models/selection with scope set to chat, a nonempty session ID, provider, model and optional effort. Choosing an effort pins that model and effort together. POST /v1/models/follow-default clears both. GET /v1/models/routing with session_id reports session, direct teammate and gateway settings in descending priority. Privacy and explicit turn controls still apply.

Agent models writes a teammate override through PATCH /v1/teammates/{id}. Selecting the primary agent edits the shared gateway default with confirmation. Control plane owns fallback and task routing. Providers reports account, API key and local engine state separately. Antigravity model discovery includes its Orchestrator variants. They have no manual effort ladder.
