export function SetupGuide({ transport }: { transport: string }) {
  if (!["telegram", "discord", "homeassistant"].includes(transport))
    return null;
  return (
    <details className="connection-setup">
      <summary>Setup instructions</summary>
      {transport === "telegram" && (
        <ol>
          <li>
            Create a bot with{" "}
            <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">
              BotFather
            </a>
            , then store its bot token below.
          </li>
          <li>
            Open the bot in Telegram and send /start. Add your numeric user ID
            and chat ID below; group chat IDs can be negative.
          </li>
          <li>
            Save and test the connection. Grant send_message for notifications;
            turn on Receive messages and reply for two-way chat.
          </li>
          <li>
            Stop Lilith’s old Telegram listener before enabling this one with
            the same token. Polling cannot share a bot with another listener or
            webhook.
          </li>
        </ol>
      )}
      {transport === "discord" && (
        <ol>
          <li>
            Create a bot in the{" "}
            <a
              href="https://discord.com/developers/applications"
              target="_blank"
              rel="noreferrer"
            >
              Discord Developer Portal
            </a>{" "}
            and store its bot token below.
          </li>
          <li>
            Enable Message Content Intent. Invite the bot with View Channels,
            Read Message History and Send Messages permissions.
          </li>
          <li>
            Use Discord Developer Mode to copy user and channel IDs. Allowed
            users can receive DMs; allowed channels can receive notifications.
          </li>
          <li>
            Save, test, grant send_message, and enable two-way chat. Desktop
            installs include the listener; headless installs need
            jaeger-agent[messaging].
          </li>
        </ol>
      )}
      {transport === "homeassistant" && (
        <ol>
          <li>
            Enter your Home Assistant server URL, then create a long-lived
            access token in its user profile and store it below.
          </li>
          <li>
            Add entity IDs such as light.studio and services such as
            light.turn_on. Save and use Test &amp; discover to check access.
          </li>
          <li>
            Grant the discovered tools you need and enable the connection.
            Service calls still require the agent’s external-action approval.
          </li>
        </ol>
      )}
    </details>
  );
}
