# Live Office assets

Live Office pairs a shared floor plan with a selected agent's room. The agent
strip below the floor selects who you see in the room, and **View** switches
between 3D, Pixel (3D), Sprite Floor (2D), and Illustrated without changing the selected agent.

**Sprite Floor (2D)** uses the original [Canvas 2D sprite painters](../packages/jaeger-ui-office/src/sprites.ts)
to draw the same [actor state](../jaeger_ai/interfaces/nexus/web/src/office/floorActors.ts)
as the 3D scene. It does not start the legacy Office simulator or use WebGL.
Drag to pan, scroll to zoom, or use the keyboard arrows, plus/minus, and 0
to reset. Click the roaming cat or use **Pet Pixel**. Illustrated remains
the separate still-image view.

## Original artwork and task frames

<img src="../jaeger_ai/interfaces/nexus/web/public/office/hq-floorplan.jpg" width="450" alt="Original illustrated Office floor plan">

| Agent | Original room | Reading frame | Additional task frame |
| --- | --- | --- | --- |
| Jaeger / Chief | <img src="../jaeger_ai/interfaces/nexus/web/public/office/room-chief.jpg" width="140" alt="Chief's command room"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/chief-reading.jpg" width="140" alt="Chief reading"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/chief-dreaming.jpg" width="140" alt="Chief asleep in the quiet room"> |
| Coder | <img src="../jaeger_ai/interfaces/nexus/web/public/office/room-coder.jpg" width="140" alt="Coder at the original workstation"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/coder-reading.jpg" width="140" alt="Coder reading"> | The original room doubles as the computer frame. |
| Ops | <img src="../jaeger_ai/interfaces/nexus/web/public/office/room-ops.jpg" width="140" alt="Ops in the server room"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/ops-reading.jpg" width="140" alt="Ops reading"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/ops-working.jpg" width="140" alt="Ops working at a computer"> |
| Researcher | <img src="../jaeger_ai/interfaces/nexus/web/public/office/room-researcher.jpg" width="140" alt="Researcher in the original library"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/researcher-reading.jpg" width="140" alt="Researcher reading an open book"> | The original room doubles as the computer frame. |
| Creator | <img src="../jaeger_ai/interfaces/nexus/web/public/office/room-creator.jpg" width="140" alt="Creator in the original studio"> | <img src="../jaeger_ai/interfaces/nexus/web/public/office/frames/creator-reading.jpg" width="140" alt="Creator reading"> | The original room doubles as the computer frame. |

The original images are unchanged. See the [task-frame art notes and prompts](../jaeger_ai/interfaces/nexus/web/src/office/illustration-art.md).

See the [Observatory Command Office concept references](office-concepts/observatory-command/README.md)
for the optional theme pilot. In Live Office, **Theme → Observatory Command**
keeps the same agent roster and active work. It swaps the floor dressing and
lighting in 3D and Pixel, and uses different artwork in Illustrated. Only
Researcher gets a different character design in this pilot.

## 3D models and the connected floor

- Individual room GLBs for [Chief](../jaeger_ai/interfaces/nexus/web/public/office/models/chief-room.glb), [Coder](../jaeger_ai/interfaces/nexus/web/public/office/models/coder-room.glb), [Ops](../jaeger_ai/interfaces/nexus/web/public/office/models/ops-room.glb), [Researcher](../jaeger_ai/interfaces/nexus/web/public/office/models/researcher-room.glb), and [Creator](../jaeger_ai/interfaces/nexus/web/public/office/models/creator-room.glb).
- The [shared robot GLB](../jaeger_ai/interfaces/nexus/web/public/office/models/shared-robot.glb) ships with walk, type, read, think, and rest clips. See the [model manifest](../jaeger_ai/interfaces/nexus/web/public/office/models/manifest.json).
- The live 3D and Pixel views use the same [floor and routing](../jaeger_ai/interfaces/nexus/web/src/office/floor.ts), [3D floor geometry](../jaeger_ai/interfaces/nexus/web/src/office/floorGeometry.js), and [robot rig source](../jaeger_ai/interfaces/nexus/web/src/office/robot.js). The connected floor is built from that source at runtime. It does not open the individual room GLBs, and the Illustrated task frames are not renders of those GLB files.

## Agent roles and activity

[Default specialist roles](../packages/jaeger-orchestration/src/jaeger_orchestration/roster.py) define the built-in agents. Gateway reports the live roster and work state. The [Office activity mapping](../jaeger_ai/interfaces/nexus/web/src/office/behavior.ts) drives both the live scene and the [Illustrated frame picker](../jaeger_ai/interfaces/nexus/web/src/office/illustration.ts). Changing the view does not start or stop agent work.
