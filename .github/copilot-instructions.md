# Project-wide instructions

Read `AGENTS.md` first; it is authoritative. Follow `PROJECT.md`, `ARCHITECTURE.md`, `TASKS.md`, `HANDOFF.md`, `docs/CONTRACTS.md`, and the target module's `docs/modules/<module>/SPEC.md`.

For **every task** create small atomic steps with explicit expected artifact/behavior, acceptance criteria, verification commands, dependencies, and rollback notes. One tested step = one Git Flow feature-branch commit. Keep task status, handoff and changelog up to date; never change production without owner approval. Respect Django modular boundaries, admin-only server CRUD, crawler proposal-only policy, 5-minute Minecraft polling and daily evenly spread crawling.
