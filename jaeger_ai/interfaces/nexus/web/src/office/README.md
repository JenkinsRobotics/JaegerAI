# Animated Office rooms

Each specialist has a separate room composition and fixed close camera, based on
`public/office/room-*.jpg`: command glass/holograms, coding triple monitors,
operations server rack, research library, and editing studio. The headquarters
map remains an optional overview. These are modeled 3D reconstructions, not the
reference images used as animated backplates.

Shared parts are furniture, equipment, material/texture generators, and one
articulated robot. Room layouts and specialty props remain distinct. No avatar
identity, credentials, inference runtime or permissions are owned by this code.

- `layouts.js`, `room.js`: individual cameras, floor plans and room assembly.
- `primitives.js`, `props.js`, `specialties.js`, `textures.js`: reusable assets.
- `robot.js`: shared rounded robot and pose application, with specialist colors.
- `behavior.ts`, `useSceneDesks.ts`: actual Gateway activity mapped to motion.
- `assets.js`, `scene.js`, `OfficeScene.tsx`: loading, rendering and lifecycle.

Typing/thinking/reading follow reported work. Research includes a shelf visit
and reading at the desk. Connected idle agents rest after 60 seconds and wake on
new work. Resting is visual: it does not pause the agent or its scheduler.
Approval requests, queued work, E-Stop and disconnection have separate states;
disconnection never masquerades as idle work. The system reduced-motion setting
is honored, and the Office motion selector persists locally.

Renderers initialize only near the viewport, release their GPU resources when
scrolled away, stop when the app is hidden, and cap their frame rates. Close rooms
use resolution-bounded contact shading. Reduced/Off modes show static poses.
Static geometry is batched and indexed;
GLB data are cached, while each renderer owns/disposes its geometry and textures.
An unavailable GLB falls back to the same source-built room; unavailable WebGL
falls back to the original illustration with a visible static-preview label.

## Rebuild portable assets

From this directory's `web` project, after `npm ci`:

```sh
node src/office/export-assets.mjs
npm test
```

The exporter writes five embedded-texture GLBs and a shared robot with portable
walk/type/read/think/rest clips to `public/office/models`. `@napi-rs/canvas` is a
build/test dependency for deterministic texture export, not a runtime dependency.
The browser uses the exported room assets and the shared procedural robot poses;
the robot GLB/clip library is also available for reuse in other 3D viewers.
