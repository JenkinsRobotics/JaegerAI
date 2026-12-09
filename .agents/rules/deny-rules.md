# Operational Safety & Deny Rules for Agents

Follow the locked engineering standard in `.agents/skills/jaeger-product-engineering/SKILL.md` on every task.

## 1. Process Management & Termination Guard
* **NEVER run `pkill -f` or `killall`:**
  * Blanket process killing risks abruptly terminating active Gateway daemons (`:33418`), Studio (`:8790`), Nexus (`:8799`), IDE servers, or user workspace processes.
  * Use explicit lifecycle commands (`./jaeger stack status|up|down|restart`) or inspect a specific PID (`lsof -i :33418`) before stopping only that process with owner authorization.

## 2. Git Staging & Index Safety
* **NEVER run blanket staging commands:**
  * `git add .`, `git add -A`, or `git commit -a` are strictly forbidden.
  * Always stage explicit, targeted paths (e.g. `git add packages/jaeger-loop/src/jaeger_loop/toolsets.py`).
  * Blanket staging risks accidentally committing untracked build caches, temporary scratch files, or sensitive configuration files.

## 3. Zero In-Repo State, Modular Ceilings & No Internal Compat Shims
* **NEVER leave temporary scratch files or caches inside `<repo>/`:**
  * Enforced by `dev/tests/test_ci_hygiene.py`.
* **NEVER grow `> 1,000 LOC` god-files (`runtime.py`, `server.py`, `store.py`, `platform_tools.py`, `nexus/serve.py`):**
  * Extract cohesive `< 800 LOC` domain modules and delegate cleanly.
* **NEVER add internal back-compat shims:**
  * When internal code moves or is deleted, update all call sites directly and delete dead code.

## 4. Single-Command Verification
* Before concluding any task or claiming completion, run mechanical verification:
  ```bash
  ./jaeger verify --evals   # Behavioral consistency evals + architectural fitness + layering + hygiene
  ./jaeger verify backend   # Full standalone package + Gateway + acceptance test suite
  ./jaeger verify --full    # Backend + evals + frontend + external jaeger-devtools contract & QA gates
  ```
