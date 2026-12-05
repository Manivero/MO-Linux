# Module: kernel

Stub directory. Contents will be added in later phases.

## Purpose

Kernel module — Linux 6.18.66 LTS configuration and build (Phase 2 S5).
Will contain:
- configs/ — defconfig + per-profile overrides (Legacy, Standard, Extended)
- patches/ — minimal project patches (empty in Phase 2)
- build-kernel.sh — wrapper for make defconfig + bzImage + modules_install

Status: Planned (Phase 2 S5).
Policy: KERNEL_POLICY.md, ADR-0006 (Proposed (pending owner approval); baseline Phase 2 S5: 6.18.65 утверждён владельцем 2026-11-29; re-pin 6.18.65 → 6.18.66 по указанию владельца 2026-12-03).
