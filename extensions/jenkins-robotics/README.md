# Jenkins Robotics Marketplace Adapter Pack

This pack provides 4 cohesive JaegerAI Marketplace connector extensions covering the **33 active Jenkins Robotics sibling repositories**.

When enabled, each adapter connects Jaeger to sibling repositories under `JAEGER_REPOS_ROOT` (defaulting to `~/GitHub`), reporting local install state, git branch/commit/dirty status, build/CLI/firmware markers, capabilities, and **fail-closed, owner-approved** dry-run install plans for any missing repositories.

## Shared Safety Contract

- **Read-only by default:** Probing and install planning never mutate disk or contact the network.
- **Fail-closed installation:** `install_repo(name, owner_approved=..., dry_run=...)` refuses execution unless `owner_approved=True` **and** `dry_run=False`.
- **Portable root resolution:** Uses `JAEGER_REPOS_ROOT` when set, otherwise `Path.home() / "GitHub"`.

## Suites & Catalog (4 Suites, 33 Repositories)

### 1. `aether-suite` (`connector` slot: `jenkins-aether-suite` — 8 repos)

| Repository | Remote | Focus |
| --- | --- | --- |
| `AetherStudio` | `JenkinsRobotics/AetherStudio.git` | Unified Aether workstation & firmware bridge |
| `Aether-CAD` | `JenkinsRobotics/Aether-CAD.git` | Parametric 3D CAD studio (Python + web UI) |
| `Aether-Animation` | `JenkinsRobotics/Aether-Animation.git` | Keyframe, rigging, and motion animation |
| `Aether-Video` | Local-only | Local video editing and compositing pipeline |
| `Aether-Vector` | `JenkinsRobotics/Aether-Vector.git` | Vector illustration and SVG authoring |
| `Aether-Sketch` | `JenkinsRobotics/Aether-Sketch.git` | Freehand digital sketching |
| `Aether-Map` | `JenkinsRobotics/Aether-Map.git` | Spatial mapping and visual node maps |
| `Aether-IO` | `JenkinsRobotics/Aether-IO.git` | Cross-app asset interchange and I/O bus |

### 2. `jp01-robotics` (`connector` slot: `jenkins-jp01-robotics` — 10 repos)

| Repository | Remote | Focus |
| --- | --- | --- |
| `Jaeger-JP01` | `JenkinsRobotics/Jaeger-JP01.git` | JP01 physical companion droid hardware platform |
| `JP01_Firmware` | `JenkinsRobotics/JP01_Firmware.git` | Embedded actuator, sensor, and E-Stop firmware |
| `JROS` | `JenkinsRobotics/JROS.git` | Jaeger Robotics Operating System middleware |
| `JaegerArena` | `JenkinsRobotics/JaegerArena.git` | Physics simulation arena & benchmark suite |
| `JaegerAvatar` | `JenkinsRobotics/JaegerAvatar.git` | Interactive 3D/web avatar & expression engine |
| `JaegerMatrixAnimations` | `JenkinsRobotics/JaegerMatrixAnimations.git` | LED matrix emotive face animations |
| `JaegerStudio` | `JenkinsRobotics/JaegerStudio.git` | Robot calibration & choreography studio |
| `Arduino-LD19` | `JenkinsRobotics/Arduino-LD19.git` | Arduino driver for LD19 2D LiDAR |
| `Arduino-STServo` | `JenkinsRobotics/Arduino-STServo.git` | Arduino driver for ST-series smart servos |
| `SCServo_JR` | `JenkinsRobotics/SCServo_JR.git` | C/C++ CMake SDK for serial bus servos |

### 3. `jenkins-fabrication` (`connector` slot: `jenkins-fabrication` — 7 repos)

| Repository | Remote | Focus |
| --- | --- | --- |
| `JenkinsCNC` | `JenkinsRobotics/JenkinsCNC.git` | Custom CNC router design & motion profiles |
| `JenkinsCNCPostProcessor` | `JenkinsRobotics/JenkinsCNCPostProcessor.git` | CAM post-processor for validated G-code |
| `Duet2CNC` | `JenkinsRobotics/Duet2CNC.git` | Duet2 RepRapFirmware CNC config & macros |
| `Jenkins3D` | `JenkinsRobotics/Jenkins3D.git` | Custom FDM 3D printer hardware & profiles |
| `JenkinsSLA` | `JenkinsRobotics/JenkinsSLA.git` | SLA resin printing hardware & workflows |
| `Autonomous_Rover` | `JenkinsRobotics/Autonomous_Rover.git` | Outdoor autonomous rover control stack |
| `TicTacToe_UR_Robot` | `JenkinsRobotics/TicTacToe_UR_Robot.git` | Universal Robots vision-guided manipulation |

### 4. `jenkins-studio-templates` (`connector` slot: `jenkins-studio-templates` — 8 repos)

| Repository | Remote | Focus |
| --- | --- | --- |
| `JenkinsRoboticsStudio` | Local-only | Local Jenkins Robotics studio web hub |
| `JaegerAI-Website` | Local-only | Official Jaeger AI product website |
| `JenkinsRobotics.github.io` | `JenkinsRobotics/JenkinsRobotics.github.io.git` | Public GitHub Pages portal |
| `JaegerTemplate` | `JenkinsRobotics/JaegerTemplate.git` | Canonical Jaeger repo template & conventions |
| `template-design-project` | `JenkinsRobotics/template-design-project.git` | Standard design project template |
| `template-engineering-complex` | `JenkinsRobotics/template-engineering-complex.git` | Complex multi-discipline engineering template |
| `template-engineering-simple` | `JenkinsRobotics/template-engineering-simple.git` | Lightweight prototype engineering template |
| `template-software-application` | `JenkinsRobotics/template-software-application.git` | Python/software application template |
