# Creator add-ons for Jaeger Market

These two optional plugins run independently. Install either from **Market → Plugins** on the local owner client, then use **Settings → Plugins** to enable it. Installation alone leaves the plugin disabled. Disabling removes its callable tools. Uninstalling removes its code and leaves the instance's media and study notes intact.

Use the matching Gateway, Loop and Tools packages from this branch. YouTube Director also needs the optional jaeger-youtube package. A full installation includes it. The plugins use the existing agent extension tools and the instance's resource governor. A busy local model or E-Stop blocks new inference. Use an authorized chat with an idle local model slot. Chat, group permissions and approvals still apply. Nothing in these plugins publishes content or buys generation credits.

## YouTube Director

In **Settings → Plugins**, find **YouTube Director**, click **Install** if needed and then **Enable**. Check for **Active**. The switch applies to all workspaces sharing this Gateway instance. Installing Generative Studio is optional.

This switch controls six extension actions and the eight existing tools for playlist lookup, audiovisual watching, research, frame analysis, search, supervised browsing, studio projects and media archiving. Group chats, phone sessions and additional workspaces use the same grant. Agents cannot activate Director through extension management. The former Studio module switch has no authority.

**Disable** blocks new calls to those tools, the corresponding Gateway endpoints, feed promotion and YouTube knowledge search. It clears the supervised YouTube browser session. An export already in progress can finish. The ordinary feed remains available. Re-enable to reopen saved episodes. Disabling does not erase files or revoke general workspace file access.

### From a reference to an episode

> Study the opening of this YouTube reference. Show me the measured cuts and pauses, describe the host's reactions, then plan an original episode about a cardboard sorting robot.

- Install FFmpeg and FFprobe. URL intake uses yt-dlp. Local inference uses the existing joint audiovisual llama-cli under the instance's `bin/video-inference` and a compatible model and projector under `models`.
- Provide an authorized YouTube link, ID or a filename from `<state_dir>/video-intake/`. If the network source refuses access, use an authorized local MP4, MOV, MKV or WebM up to 120 MiB. Keep that file available for recall. A changed file gets its own study record.
- For long videos, call `capture_window` with a public YouTube URL and a whole-second `start_s`. This takes up to 12 seconds and checks both tracks. Pass its returned filename to `study_video` at offset 0. Add `reference_start_s` to clip-relative observations. A capture alone gives no evidence of the contents. The downloader checks the plugin's private `.venv/bin/yt-dlp` first and otherwise uses the installed CLI. Use a current yt-dlp with its JavaScript runtime.
- `study_video` analyzes up to 12 seconds at 4 fps with synchronized audio. It stores measured cuts, quiet intervals, a suggested technique and unverified model notes in `director.sqlite3` keyed by file digest and start time. This is shared evidence that survives restarts. Model weights stay unchanged.
- Omit `start_s` to resume at the first gap. Report `covered_s` against `duration_s`. A null `next_start_s` can leave a container tail under 40 ms. Model estimates can be wrong. Use the measured times for editing. A quiet interval means at least 150 ms below −40 dB. Neither a quiet interval nor the absence of one identifies spoken words.
- `remix_plan` takes the same source and an original `topic`. It returns up to four studied windows and 18 shots with image prompts and suggested avatar and audio cues. Each window has its own time origin. Window boundaries are identified separately from detected scene changes. Pass the next window's `start_s` for later material.
- Use `episode` with `create` to save the title, topic, hook, script and target duration. Keep the returned episode ID. The actions `list`, `get`, `edit`, `research_plan`, `toolchain`, `advance` and `export_otio` cover revision and handoff. Editing a script clears prior approval. Agents can advance through owner review. Only the local owner can mark an episode ready for publication.
- For `cut_draft`, add `footage`, an ordered array of original filenames under `<state_dir>/creator-footage/`. Provide one file per planned shot, each at least as long as its shot and at most 120 MiB. It cuts from each file's beginning and saves a silent 960×540, 24 fps H.264 MP4 in `creator-drafts/`. Keep narration, avatar performance and co-host audio separate for the final edit. Identical copies of the reference are rejected. The owner must still check rights for each asset.
- Use `finish_video` with the episode ID, the filename of the resulting draft and an original WAV in `creator-footage/`. The recording must fit the cut. Shorter commentary gets silence at the end. Each input is limited to 120 MiB. Director checks the video and audio durations, saves an H.264/AAC MP4 under `creator-drafts/` and indexes it in the episode archive. Review this file locally before any upload. The tool does not upload, schedule or publish.

## Generative Studio

> Create a thumbnail of a tiny orange sorting robot in a blue workshop. Keep the seed so we can revise the lighting later.

The workflow draws on the image and cinema tools in [Open Generative AI](https://github.com/Anil-matcha/Open-Generative-AI). This version renders still images locally. It uses PyTorch, Diffusers, Transformers, Pillow and a cached fp16 safetensors copy of [SDXL Turbo](https://huggingface.co/stabilityai/sdxl-turbo). The worker runs offline and exits before releasing its model lease. Apple Silicon GPU inference was tested. CPU rendering may exceed the 180-second timeout.

- `generate_image` takes a short original prompt, an optional 31-bit seed and one of `thumbnail` (768×432), `portrait` (432×768) or `storyboard` (640×360). Use a shot prompt from YouTube Director or write your own. Draft PNGs and prompt metadata live under `<state_dir>/generated-images/`.
- `image_history` retrieves the ten most recent drafts. Agents can use the existing chat media tool to show drafts in the current chat.

## Agent example

Discover active schemas with `extension_list`. Call `extension_call` with a payload like the following, checking both the receipt and the output before reporting success. On strict clients, serialize the inner object into the string field `arguments_json` and leave `arguments` empty.

```json
{"plugin_id":"youtube-director","tool_name":"study_video","arguments":{"source":"pilot.mp4"}}
```

```json
{"plugin_id":"youtube-director","tool_name":"remix_plan","arguments":{"source":"pilot.mp4","topic":"Can a tabletop robot sort cardboard?"}}
```

```json
{"plugin_id":"youtube-director","tool_name":"episode","arguments":{"action":"create","title":"Can a tabletop robot sort cardboard?","hook":"Three boxes. One tiny gripper."}}
```

Use the returned ID and actual draft filename in the review step.

```json
{"plugin_id":"youtube-director","tool_name":"finish_video","arguments":{"episode_id":"yt_0123456789","draft":"0123456789abcdef0123456789abcdef.mp4","narration":"commentary.wav"}}
```

```json
{"plugin_id":"generative-studio","tool_name":"generate_image","arguments":{"prompt":"A tiny orange sorting robot on a blue workbench, studio lighting","format":"thumbnail","seed":42}}
```

Before commercial use, review the [model terms](https://stability.ai/license) and [YouTube monetization policies](https://support.google.com/youtube/answer/1311392). Add substantive original commentary and production. A similar editing rhythm does not establish eligibility.

## Verification

The lifecycle test in `packages/jaeger-gateway/tests/test_youtube_director_lifecycle.py` covers Settings, failed activation, tool visibility, service teardown and project recovery. The regression suite in `packages/jaeger-gateway/tests/test_creator_market.py` covers local-owner install, disabled defaults, discovery, failure receipts, duplicate intervals, restart, media timing, original-footage export, narration and image history. The group replay in `test_group_chat_tool_execution.py` exercises an owner-addressed specialist with the real tool registry. An isolated inference check still needs the local models and an authorized audiovisual clip.
