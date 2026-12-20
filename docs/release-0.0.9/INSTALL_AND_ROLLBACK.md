# Mac test installation and recovery

Use a dedicated Apple Silicon test Mac. This is an internal build. Do not replace an active work machine or disable Gatekeeper to run it.

## Prepare and install

1. Start with a fresh macOS account. Record the OS build, memory, available storage, bundle checksum and source revision. Check the downloaded file against SHA256SUMS from the trusted build record. Allow at least 2 GB free for setup and more for model downloads.
2. Before an upgrade, quit JaegerAI and stop its existing Gateway using the current installation's controls. Save the previous installer, app, login item, profile and workspace on private storage. Keep unrelated agents running. Resolve a port conflict with the service owner.
3. Extract the entire ZIP. Double-click **Install Jaeger AI.command**. The Terminal progress window opens automatically. Setup checks the app and payload, downloads the Python installer and required wheels, then starts a temporary Gateway to check the UI. An interrupted download can be retried. If the OS blocks execution, stop and record the message.
4. Allow the JaegerAI background item if macOS prompts. Expect one app in your user Applications folder and one Gateway on 127.0.0.1 port 33418. Relaunch after logout and verify a single instance. A Terminal session should never have to stay open.
5. In a new chat, open setup, save a name and review the plan test before signing in. Verify billing with the provider. Try **Plan my day** using sample data. Deny one file action, check no file exists, then approve a new request. Compare the file with the requested contents. Refuse camera and microphone prompts during this test.

## Private phone trial

This is an engineering trial for the stock Hermes app. The product guide still needs testing by a new user.

- Use a dedicated private Tailscale network on the Mac and iPhone. Confirm both devices are connected. Restrict access to the intended test devices. Inspect existing Serve routes first. Do not overwrite another service.
- In setup, expand **Pair an iPhone** and create a login. The displayed device ID and password grant chat and approval authority. Keep them out of logs, recordings and screenshots. Open only the dedicated phone listener through private HTTPS. If port 8445 is free, run `tailscale serve --https=8445 http://127.0.0.1:33419` in a dedicated Terminal window. Leave it open during the trial. If the port is in use, choose another free HTTPS port. Inspect the result with `tailscale serve status`. See [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve). Never use Funnel, router forwarding or port 33418 for this.
- In [Hermes Agent by Nous Research](https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627), add a separate self-hosted connection and choose Direct. Enter the full HTTPS address printed by Serve, including its port. Omitting a custom port can open a different server. Keep previous connections saved. Use device credentials if supported. If it requires another login flow, record the app build, method, path and redacted error. Implement missing behavior in Jaeger's Gateway. Do not substitute a second Hermes server.
- Test login, a streamed turn, approval, denial, reopening the Mac transcript, reconnect and revocation on home Wi-Fi. Repeat on cellular with Wi-Fi disabled and the private connection enabled. Check failure with the private connection off. Revoke the device and confirm the open socket and subsequent logins fail. Press Control-C in the dedicated Serve window. Check that only the test route disappeared.

### Existing Hermes sign-in for an internal trial

An operator can link one active Jaeger chat pairing to the existing local Hermes dashboard login. Set both variables in the isolated Gateway process and restart that process. `JAEGER_PHONE_HERMES_CONFIG` holds the absolute path to the local Hermes YAML file. `JAEGER_PHONE_HERMES_DEVICE` holds the chosen device ID. Leave both unset for the usual independent pairing. Never copy the password, password hash, or dashboard secret into the environment or the build.

The phone signs in with the configured Hermes username and password. Its Jaeger access stays tied to that pairing. The generated device password for the linked pairing is disabled while linked. Revoking the device disconnects live sockets. Changing the config file requires a new sign-in. To unlink, revoke that pairing, remove both variables from the isolated Gateway process and restart it. Retain other routes and services that are still in use.

Expect one **JaegerAI** profile and this Gateway's chat history. The older Hermes server keeps its own profiles and chats. In a device test, check both the profile list and its most recent chat. Send text and confirm a streamed response and the saved transcript after a reconnect. A successful sign-in alone cannot prove the app displayed a reply. Remote workspace discovery and administrative dashboards are outside the paired chat scope.

## Recovery

- The private stage lives in `~/Library/Application Support/JaegerAI/build.*`. Keep it in place while installed. The launch item references that environment. Inspect `smoke.log` or `gateway.log` privately. For upgrades the stage can contain `previous.plist`, `previous.app` and `previous-profile`. That profile copy excludes virtual environments, sockets and locks. It may contain sensitive material. Keep an independent backup.
- Startup errors trigger an attempt to restore the prior service and app. Profile migration and user-created files need separate review. Quit the new app and disable only the **com.jenkinsrobotics.jaeger.installed-gateway** item before restoring. Preserve the current state under a new name.
- Restore the matching app and login configuration from backup or reinstall the previous trusted package. Restore a compatible profile while the service is stopped. Reconnect accounts if necessary. Confirm version, one Gateway, saved sessions, workspace files and a sample tool action after login. Keep both backups until checked.
- For removal, revoke paired devices and cloud access first. Quit, unload only the named login item, then archive its plist and app. Preserve the profile and workspace unless the owner expressly asks to erase them. Do not remove shared runtimes.
