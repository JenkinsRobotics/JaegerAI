import { useEffect, useState } from "react";
import { api } from "../api";
import { SettingsPage } from "../SettingsPage";
import { PermissionRules } from '../product/PermissionRules';
type Policy = {
  host_mode: string;
  tools_enabled: boolean;
  read_only: boolean;
  pending: unknown[];
};
export function Permissions() {
  const [policy, setPolicy] = useState<Policy>(),
    [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api<Policy>("/api/permissions").then(
      (p) => {
        if (live) setPolicy(p);
      },
      (e) => {
        if (live) setError(String(e));
      },
    );
    return () => {
      live = false;
    };
  }, []);
  return (
    <SettingsPage
      title="Permissions & safety"
      hint="Control access for the primary agent and its connected tools."
    >
      {error && <p role="alert">{error}</p>}
      <PermissionRules />
      <section className="settings-section">
        <h2>Current access</h2>
        <p>Host policy: {policy?.host_mode || "Loading…"}</p>
        <p>
          Agent tools:{" "}
          {policy
            ? policy.tools_enabled
              ? policy.read_only
                ? "Read only"
                : "Enabled"
              : "Disabled"
            : "Loading…"}
        </p>
        <a href="#config-tools">Choose enabled tools and read-only access →</a>
      </section>
      <section className="settings-section">
        <h2>External actions</h2>
        <p>
          Integration calls require an enabled connection, a named tool grant
          and approval for each action. Discord and Slack also require allowed
          channel IDs. Requests appear in this window; denying, cancelling or
          leaving one unanswered prevents execution.
        </p>
        <p>
          A host with its own confirmation policy retains control. Hardware and
          privileged operations remain subject to host permissions; desktop
          approval does not bypass them.
        </p>
        <a href="#config-integrations">Manage connections and grants →</a>
      </section>
      <section className="settings-section">
        <h2>Helpers and autonomous work</h2>
        <p>
          Jaeger AI’s Gateway controls delegation, autonomy, the resource governor and emergency stop. Conversation tool restrictions can narrow that policy; they cannot grant additional authority.
        </p>
        <a href="#config-cadence">Autonomy and limits →</a> ·{" "}
        <a href="#helpers">Helper limits →</a>
      </section>
      <section className="settings-section">
        <h2>Data and identity</h2>
        <p>
          Avatar packs and skills cannot grant permissions. API credentials are
          stored separately from packs and conversations. The local server
          rejects requests from other web pages.
        </p>
        <a href="#credentials">Credentials →</a> ·{" "}
        <a href="#data-settings">Data controls →</a>
      </section>
    </SettingsPage>
  );
}
