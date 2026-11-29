import { EmailDelivery } from "./EmailDelivery";
import { useSetting } from "./userPreferences";
import { useEffect, useState, type ReactNode } from "react";
import { Row, Switch } from "./BrowserSettings";

export function Card({
  title,
  description,
  children,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section>
      <h2>{title}</h2>
      {description && <p>{description}</p>}
      <div className="jg-browser-card">{children}</div>
    </section>
  );
}

export function GeneralSettings({ children }: { children?: ReactNode }) {
  const [context, setContext] = useSetting("contextUsage");
  const [shortcut, setShortcut] = useSetting("sendShortcut");
  const [awake, setAwake] = useSetting("keepAwake");
  const [completion, setCompletion] = useSetting("completionAlerts");
  const [approval, setApproval] = useSetting("approvalAlerts");
  const [sound, setSound] = useSetting("sound");
  const [predictions, setPredictions] = useSetting("predictions");
  const [permission, setPermission] = useState(() =>
    typeof Notification === "undefined" ? "unavailable" : Notification.permission,
  );

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>General &amp; Composer</h1>
        <p>Every toggle below is live and persisted. For Gateway execution approvals and safety locks, open Permissions &amp; Safety.</p>
      </header>

      <Card title="Composer">
        <Row
          title="Show follow-up question predictions"
          description="Suggest a helpful follow-up question in the idle composer after each reply."
        >
          <Switch
            name="Show predictions"
            value={predictions === "on"}
            onChange={() => setPredictions(predictions === "on" ? "off" : "on")}
          />
        </Row>
        <Row title="Show context window usage" description="Display estimated context usage above the chat composer.">
          <Switch
            name="Show context window usage"
            value={context === "on"}
            onChange={() => setContext(context === "on" ? "off" : "on")}
          />
        </Row>
        <Row title="Send shortcut" description="Shift+Enter always inserts a new line.">
          <select aria-label="Send shortcut" value={shortcut} onChange={(e) => setShortcut(e.target.value)}>
            <option>Enter</option>
            <option>⌘ / Ctrl + Enter</option>
          </select>
        </Row>
      </Card>

      <Card title="Device &amp; Desktop Notifications">
        <Row
          title="Prevent sleep while running"
          description="Keep this screen awake during active runs while Jaeger is visible, on supported devices."
        >
          <Switch
            name="Prevent sleep while running"
            value={awake === "on"}
            onChange={() => setAwake(awake === "on" ? "off" : "on")}
          />
        </Row>
        <Row title="Desktop alerts" description="Deliver notifications from this WebUI while it is open.">
          <button
            type="button"
            disabled={permission !== "default"}
            onClick={async () => {
              try {
                setPermission(await Notification.requestPermission());
              } catch {
                setPermission("unavailable");
              }
            }}
          >
            {permission === "default" ? "Enable desktop alerts" : permission}
          </button>
        </Row>
        <Row title="Turn completion notifications" description="When to alert you that Jaeger has finished a turn.">
          <select
            aria-label="Turn completion notifications"
            value={completion}
            onChange={(e) => setCompletion(e.target.value)}
          >
            {["Only when unfocused", "Always", "Never"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </Row>
        <Row title="Permission request alerts" description="Show desktop alerts when Jaeger requests your approval.">
          <Switch
            name="Enable permission notifications"
            value={approval === "on"}
            onChange={() => setApproval(approval === "on" ? "off" : "on")}
          />
        </Row>
        <Row title="Notification sound" description="Sound behavior for desktop alerts.">
          <select aria-label="Notification sound" value={sound} onChange={(e) => setSound(e.target.value)}>
            <option>Default</option>
            <option>Silent</option>
          </select>
        </Row>
        <Row title="Open source notices" description="MIT / Apache-2.0 attributions for donor components.">
          <a
            href="https://github.com/JenkinsRobotics/JaegerAI/blob/master/THIRD_PARTY_NOTICES.md"
            target="_blank"
            rel="noreferrer"
          >
            View
          </a>
        </Row>
      </Card>

      {children && (
        <section>
          <h2>Jaeger Runtime Controls</h2>
          {children}
        </section>
      )}
    </div>
  );
}

export function NotificationSettings({ baseUrl }: { baseUrl: string }) {
  const [adapters, setAdapters] = useState<string[]>([]);

  useEffect(() => {
    void fetch(`${baseUrl}/v1/channels/status`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d && Array.isArray(d.configured_adapters)) {
          setAdapters(d.configured_adapters.filter((a: string) => a !== "local_log"));
        }
      })
      .catch(() => {});
  }, [baseUrl]);

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Notifications &amp; Channels</h1>
        <p>Live Gateway email delivery and external messaging channels (Telegram, Discord, Slack, iMessage).</p>
      </header>
      <EmailDelivery baseUrl={baseUrl} />
      <Card
        title="Connected Messaging Channels"
        description="Managed by the Gateway ChannelHub. Configure new tokens via ./jaeger channels setup."
      >
        {adapters.length === 0 ? (
          <Row title="No external channels configured" description="Run ./jaeger channels setup in terminal to connect Telegram, Discord, Slack, or iMessage.">
            <span className="jg-muted">Local only</span>
          </Row>
        ) : (
          adapters.map((name) => (
            <Row key={name} title={name} description="Active external relay adapter.">
              <span className="jg-pill jg-pill--ok">Configured</span>
            </Row>
          ))
        )}
      </Card>
    </div>
  );
}
