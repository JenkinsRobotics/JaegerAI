# Workflow plugins in Jaeger 0.0.9-dev

Open Search (⌘K), choose **Market → Plugins** and click **Install**. Review the install prompt, then open **Settings → Plugins → Enable**. You can pin Market under **Market → Jaeger tools → Sidebar shortcuts**. Pinning changes navigation only.

The ten optional workflows below start off on a fresh profile. If you used these tools before the migration, install and enable the ones you want to keep using. The old module flags do not grant access. The Gateway retains existing data, including mail configuration and account permissions. Review any existing mail automation or idle game settings before re-enabling those plugins.

| Plugin | Available after enablement |
| --- | --- |
| Avatar Production Studio | Script-to-MP4 rendering, animated scenes, voice and captions, performance loops, recording and green-screen compositing |
| Camera Production | Local Insta360 intake and stitched MP4 export |
| YouTube Publisher | Review drafts, approved channel uploads, scheduling and read-only channel reports |
| Fitness Coach | Workout sessions, preferences, cues, rest and recovery |
| Personal Finance | Financial records and owner-reviewed proposals |
| Shopping & Travel | Watchlists, price snapshots and itineraries |
| Smart Home | Apple Home and desk lighting through existing device controls |
| Mail Manager | Apple Mail and Mail Steward tools, native requests and scheduled checks |
| Minecraft | Game client, cooperative actions and idle hooks |
| Worldview | Session-scoped event, map and layer controls using the existing fixture-backed service |

## Rehearse a presenter

Install **Avatar Production Studio** from **Market** and enable it in **Settings → Plugins**. Open **Home**, choose a local VRM model from the character switcher and select **Preview presenter**. The rehearsal uses local speech with timed expressions and gestures. **Stop preview** ends the take. A linked session can also direct the active presenter with `avatar_perform`. Check the selected model’s terms before using it on a monetized channel.

## Render a presenter draft

Ask Jaeger to make a narrated video in **Avatar Production Studio**. For example, “Make a short video about why we see lightning before hearing thunder. Use our presenter and give me the local MP4 for review.” The agent writes the narration and calls the enabled plugin. You can also open **Settings → Plugins → Open Avatar Production Studio**, enter narration, choose a local VRM and select **Render draft**. **Render robot demo** produces the rehearsed sorting example. Both use the same renderer. No camera or screen sharing is required for scripted drafts.

The Market tool is `avatar-production.render_presenter`. Agents discover its current schema with `extension_list` and invoke `extension_call` with the plugin ID, tool name and `arguments_json`. Supply one of `script`, `scenes` or `demo=true`. The optional `avatar` selects a local asset name, SHA or pack ID. Automatic selection prefers library assets tagged for everyone, then sorts by asset ID. This is not a license check. The default voice is `af_heart`.

```json
{
  "title": "ROBOT LAB",
  "scenes": [
    {"text":"Can a camera see in the dark?", "headline":"Vision in the dark", "visual":"robot", "gesture":"tilt"},
    {"text":"An infrared sensor can detect light our eyes cannot see.", "headline":"Infrared light", "visual":"signal", "emotion":"thinking", "move":"point"}
  ]
}
```

The plugin synthesizes each line and times cues from the resulting PCM audio. Automatic direction uses punctuation and keywords. Explicit scenes can set gestures, pose moves, emotions, headings and visual presets (`studio`, `robot`, `orbit`, `signal`). For subject-specific artwork set `image` to a local JPEG or PNG basename in `creator-footage` or `generated-images`. A `reference` MP4 basename in `video-intake` or `creator-footage` requests a motion comparison over up to 18.5 seconds at 4 Hz. This measures motion in the right-side host region, without training a model or including reference footage in the draft.

Exports use a local VRM, the Gateway voice engine, the matching WebUI build, Playwright Chromium, FFmpeg and ffprobe. The optional Gateway `presenter` extra includes Playwright, Pillow and OpenCV. Install Chromium with the Gateway environment’s `playwright install chromium`. Each take supports 6,000 characters, 100 scenes and up to six minutes of audio. Render one take at a time. The plugin verifies both tracks and frame count before saving an H.264/AAC 720p30 MP4 in `creator-drafts`. Upload remains a separate owner-reviewed Publisher action.

To exercise the actual agent renderer in tests, set `JAEGER_TEST_PRESENTER_VRM` to a local model and `JAEGER_WEBUI_DIR` to the built UI, then run `packages/jaeger-gateway/tests/test_presenter_studio.py`. The test uses an isolated profile and checks revocation after disabling the plugin.

## Make an original video

1. Install **YouTube Director** for audiovisual study, edit planning and drafts. Tell the agent which part of a reference to study. Check the reported coverage and visual observations. Use your own footage and commentary. **Generative Studio** is a separate opt-in for local thumbnail and storyboard images with a cached model.
2. For camera footage, place original files directly in the profile's `creator-footage` directory. Ask for `camera_intake`. Stitch raw INSV files in Insta360 Studio before using `camera_export`. The default is CPU H.264. On supported Macs request `hardware=true` to use VideoToolbox.
3. In **Settings → Plugins**, select **Open Avatar Production Studio** in the local WebUI. Share the screen and the green-screen avatar window separately. The microphone is optional. Start and stop the take, then save each WebM track to `creator-footage`. A take is limited to five minutes. Use a browser with display capture and WebM recording support.
4. Ask the agent to use `composite_avatar` with screen and avatar filenames and optional WAV or WebM narration. Use `draft=true` when the screen file is already in `creator-drafts`. The avatar is keyed into the lower right. Narration replaces screen audio. The result is a new review MP4 in `creator-drafts`. The local processing tools require FFmpeg and FFprobe and accept files up to 8 GiB.
5. Watch the complete draft, check attribution and rights, and verify the channel and metadata before any upload.

## Publisher controls

Use a Google desktop OAuth client configured for the YouTube Data and Analytics APIs. Keep the client JSON at `secrets/youtube_oauth_client.json` inside the Gateway profile. In the local WebUI choose **Open YouTube Publisher → Connect YouTube**. Publisher keeps its own credential in `secrets/youtube_publisher_token.json`. Disabling a plugin leaves local credentials and drafts intact. Revoke access in the Google account when disconnecting permanently.

The agent can use `prepare_upload` for a local MP4 or request `channel_analytics` for a date range. Preparation defaults to private. Scheduled videos require a future timestamp with a timezone and private visibility. Enter the review ID on the Publisher page. Review the destination channel, filename, digest, visibility, time and metadata. Only the local owner route can confirm the exact plan. Confirmations expire after 30 minutes and are single use. Changing the file or channel requires another review. Reloading, disabling or reconnecting clears pending reviews. If the network response is lost, check YouTube Studio before retrying. Disabling the plugin cannot retract an upload already accepted by YouTube or cancel its schedule.

See Google's [upload API](https://developers.google.com/youtube/v3/docs/videos/insert), [scheduling fields](https://developers.google.com/youtube/v3/docs/videos#status.publishAt) and [channel analytics](https://developers.google.com/youtube/analytics/reference/reports/query). Channel eligibility and API project restrictions still apply.

## Runtime boundary

The Market installs a separate manifest and entry point per plugin. The Gateway owns policy, shared state, tool registries, sessions, authentication and resource limits. Each active workflow registers native tools or extension actions. Native tools retain their original approval policy. Legacy switches cannot turn on these plugins. A disable revokes cached native handlers and blocks new requests. The browser recorder checks access while open. Ordinary character presentation remains available without Avatar Production Studio.

These are in-process plugins. The workflow switch controls access within Jaeger and provides no operating-system sandbox. Local data and optional packages remain in place on uninstall. The development build contains four wheels and a Nexus WebUI bundle for the matching Jaeger checkout. It requires the rest of the runtime and its optional dependencies.

### Working in Studios

Open **Extensions → Plugins**, install the desired pack and enable it in **Settings → Plugins**. Choose **Open … in Work**, or use **Work → Studios**. Pin a studio or project with the pin beside its tab. Avatar Production Studio provides narration and overlay tools. YouTube Director provides reference analysis, shot planning, rough cuts and narration. Generative Studio and Camera Production add image generation and clip export when enabled. Each action still needs the underlying plugin's models, assets and local dependencies.

In an active chat, **Open in Work** returns to the project behind the latest studio result. Use **Regenerate** for a new version. **Library → Studio outputs** retains completed results for local review. Cancellation takes effect at checkpoints. Publisher account setup and approval remain in the dedicated YouTube Publisher owner page.
