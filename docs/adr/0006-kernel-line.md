# ADR-0006 — Kernel line, baseline, and patch policy

- **Status:** Proposed (pending owner approval). Решение по версии ядра принято владельцем отдельно от формального принятия ADR (2026-11-29): одобрен re-pin 6.18.59 → 6.18.65 LTS как baseline для Phase 2 S5 — с обязательной фиксацией SHA256, detached GPG signature, проверки полного fingerprint подписанта по официальной странице kernel.org, результата `gpg --verify` и build log; на S2 выполняется повторная проверка актуальности линии 6.18.y. Уточнение 2026-12-03: по указанию владельца выполнен re-pin 6.18.65 → 6.18.66 (Linux 6.18.66 опубликован 2026-11-30, последний 6.18.y longterm по kernel.org/releases.json на 2026-12-03); kernel policy и выбор ветки 6.18.y не менялись. Уточнение 2026-11-29 по требованию владельца: прямой записи об ответе владельца на вопрос Q1 (2026-10-31) в репозитории нет; записи самого агента не используются как доказательство решения владельца; ADR-0001..0006 не объявляются Accepted задним числом. REPORT.md (таблица «Decisions needed from the owner», Q1) содержит только рекомендацию агента («YES — all 7 ADRs have revisit triggers»), OWNER DECISION — Phase 2 Build Environment (2026-10-31, IMPLEMENTATION_LOG.md) утверждает только конфигурацию Build VM и порядок работ, а формулировка «Accepted (sign-off Q1, 2026-10-31)» присутствует в PROJECT_STATUS.md (Component status на HEAD `6f8f1b8`) как запись агента, внесённая начальным коммитом `27ca0bd`. Формальное принятие ADR-0006 (Proposed → Accepted) остаётся незавершённым до явного подтверждения владельцем. Та же оговорка относится к ADR-0001..0005.
- **Date:** 2026-10-30
- **Phase origin:** Phase 0
- **Decision owner:** Project owner (§8 — affects compatibility and maintenance horizon)
- **Confidence:** Verified upstream state (kernel.org/releases.json, 2026-10-30)

## Context

§7 of Project Initiation v2 fixes the policy: «База — upstream Linux LTS. Собственная ветка = минимальный набор патчей поверх LTS + конфигурации по профилям». This ADR pins **which LTS line** is the base, records the version verification, and sets the patch policy.

Project Initiation v2 §6 lists "Ядро: см. раздел 7" as one of the comparison points but does not enumerate alternatives to LTS — there is no real alternative for a source-based distribution that wants long-term CVE backports. The choice is **which LTS line**.

## Upstream verification (2026-10-30)

Retrieved from `https://www.kernel.org/releases.json`:

| Version | Moniker | Released |
|---|---|---|
| 7.3 | mainline | 2026-10-18 |
| 7.2.13 | stable | 2026-10-26 |
| **6.18.59** | **longterm** | **2026-10-26** |
| 6.12.114 | longterm | 2026-10-21 |
| 6.6.160 | longterm | 2026-10-21 |
| 6.1.190 | longterm | 2026-10-15 |
| 5.15.223 | longterm | 2026-10-15 |
| 5.10.272 | longterm | 2026-10-15 |

Active LTS lines as of today: **6.18.y, 6.12.y, 6.6.y, 6.1.y, 5.15.y, 5.10.y** (per kernel.org longterm list).

**Re-pin (2026-11-26):** kernel.org/releases.json shows `6.18.65` as the current `6.18.y` longterm patch release (mainline 7.4-rc4, stable 7.3.6). Project pin updated 6.18.59 → 6.18.65 per owner preliminary approval (2026-11-26). The 2026-10-30 table above is kept verbatim as the Phase 0 verification record.

**Re-pin (2026-12-03):** kernel.org/releases.json shows `6.18.66` as the current `6.18.y` longterm patch release (released 2026-11-30; the only 6.18.y entry, iseol false; tar.xz + tar.sign verified by HTTP HEAD on cdn/www.kernel.org; announcement LWN 1110574). Project pin updated 6.18.65 → 6.18.66 **by owner instruction 2026-12-03** (rev. 5); 6.18.65 was approved by the owner 2026-11-29 as the Phase 2 S5 baseline. Kernel policy and the 6.18.y branch choice are unchanged; the S2 actuality re-check rule is preserved (a 6.18.y newer than 6.18.66 → STOP, owner decision).

LFS 13.1-systemd bundles **Linux 7.1.8** for its host kernel default. Our project diverges from that.

## Options considered

| Option | LTS until (approx.) | Newer drivers | Maintenance horizon | Risk on legacy HW |
|---|---|---|---|---|
| **Linux 6.18.y LTS** (latest retired mainline → longterm) | late 2027 / early 2028 | broadest among LTS | shortest remaining | low |
| **Linux 6.12.y LTS** | end of 2027 | slightly fewer than 6.18 | medium | very low |
| **Linux 6.6.y LTS** | end of 2026 | fewer | shortest of the realistic choices | very low — battle-tested |
| **Linux 7.x stable** | N/A — not LTS | newest | none — fast-moving | medium (rapid API churn) |
| **Linux 6.1.y LTS** | end of 2026 | older | shortest | very low — battle-tested |

## Decision

Adopt **Linux 6.18.y LTS** as the project baseline kernel line, pinning **6.18.66** for the first kernel build (Phase 2 S5; owner re-scope 2026-10-31 перенёс первую сборку ядра из Phase 3 в Phase 2 — см. PHASE2_PLAN.md §2 S5; версия 6.18.65 утверждена владельцем 2026-11-29 как baseline Phase 2 S5; 2026-12-03 — re-pin 6.18.65 → 6.18.66 по указанию владельца: Linux 6.18.66 опубликован 2026-11-30, последний 6.18.y longterm по kernel.org/releases.json на 2026-12-03; kernel policy и выбор ветки 6.18.y НЕ менялись — формальное принятие самого ADR остаётся «Proposed (pending owner approval)», см. Status). Re-pin to the latest 6.18.y patch release at the start of each build cycle (Phase 2 S5, Phase 3, Phase 4, Phase 5, etc.). All kernel sources are fetched from `https://cdn.kernel.org/pub/linux/kernel/v6.x/`.

The project kernel branch is named `proj/6.18.y-lts` and starts as a verbatim `v6.18.66` tag. No project patches are added in Phase 0 — Phase 10 will add the first measurable patch.

## Rationale

1. Project Initiation v2 §7 fixes the policy: upstream LTS, minimal patches. The only question is which LTS.
2. 6.18.y is the **most recent LTS line** (kernel.org moniker `longterm`), giving us the newest driver support without going to non-LTS 7.x mainline.
3. 7.x is excluded — it is `mainline`/`stable`, not `longterm`. The project owner wants LTS for CVE backport discipline.
4. Older LTS lines (6.12, 6.6, 6.1) are also valid; we choose 6.18 because newer drivers (especially for newer Intel/AMD Wi-Fi and audio codecs found in "old but not ancient" laptops from 2018–2020) appear in 6.16–6.18 and would otherwise need backporting.
5. Divergence from LFS 13.1-systemd's bundled 7.1.8 is intentional and recorded in `docs/AUDIT_FINDINGS.md` (AUDIT-001).

## Patch policy (per Project Initiation v2 §7)

- Project patch branch `proj/6.18.y-lts` contains **only** patches with: (a) stated problem, (b) affected subsystem, (c) before/after benchmark, (d) maintenance-cost-at-LTS-bump analysis, (e) upstream submission plan.
- No rewrites of scheduler, MM, VFS, or network stack for "own code" reasons.
- Configuration first; sysctl tuning second; patches third — and only with measurable benefit.
- Generic release kernel config: built from the **hardware compatibility matrix** in `TARGET_HARDWARE.md`. `localmodconfig` is forbidden for release builds.
- Stable upstream `v6.18.66` baseline is always kept as a fallback boot entry.

## Consequences

- Positive: predictable maintenance horizon; broad driver support; aligned with §7's policy.
- Negative: every LTS bump requires a rebase of the project patch set (currently empty, so no immediate cost).
- Risks: 6.18.y may EOL during the project's lifetime; revisit triggers below handle this.

## Revisit triggers

- kernel.org retires 6.18.y from longterm → re-pin to the next- LTS line (likely 6.12.y or 7.x-LTS once it exists).
- A target driver is missing from 6.18.y but present in 7.x mainline → consider backport (preferred) or LTS-line bump (if backport is unmaintainable).

## Verification plan

- **Verified (build):** kernel 6.18.66 builds from `linux-6.18.66.tar.xz` with our generic config without errors (Phase 2 S5).
- **Verified (QEMU):** boots to PID 1 systemd; `uname -r` reports `6.18.66` (Phase 2 S7).
- **Verified (hardware):** boots on at least one Legacy, one Standard, one Extended target (Phase 4).

## Source verification (Phase 0)

The kernel tarball URL is reachable:

```
$ curl -sI https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.59.tar.xz
HTTP/2 200
content-type: application/x-xz
```

Re-pin verification (2026-11-26):

```
$ curl -sI https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz
HTTP/2 200
$ curl -sI https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.sign
HTTP/2 200
```

SHA256 will be computed in `sources.lock` after download (Phase 2). A `.tar.sign` detached PGP signature is published by kernel.org maintainers. HTTP 200 alone is not proof of authenticity, so the Phase 2 S2 procedure makes the signature check mandatory (owner requirement 2026-11-29): fetch `linux-6.18.66.tar.sign` together with the tarball, import the signer key, compare its fingerprint with the one published at `https://www.kernel.org/category/signatures.html` (Greg Kroah-Hartman `647F 2865 4894 E3BD 4571 99BE 38DB BDC8 6092 693E` or Sasha Levin `E27E 5D8A 3403 A2EF 6687 3BBC DEA6 6FF7 9777 2CDC` for stable releases; Linus Torvalds `ABAF 11C6 5A29 70B1 30AB E3C4 79BE 3E43 0041 1886` for mainline), run `xz -cd linux-6.18.66.tar.xz | gpg --verify linux-6.18.66.tar.sign -` and require «Good signature»; any BAD signature or unexpected signer stops S2. The full step list is in PHASE2_PLAN.md §2 S2 and KERNEL_POLICY.md §1.

Actuality re-check at S2 (owner requirement 2026-11-29; preserved through the 2026-12-03 re-pin): before the download, `https://www.kernel.org/releases.json` is fetched again; if the current `6.18.y` longterm release is newer than 6.18.66, the fact is recorded in the S2 build log and S2 stops for an owner decision — the baseline 6.18.66 (re-pin 2026-12-03, supercedes 6.18.65) is not silently bumped (known security fixes of the 6.18.y series since 6.18.56 — in particular sa-13.1-102, CVE-2026-98432 — are covered by 6.18.66; sa-13.1-141 (AMD IOMMU, CVE-2026-99591) is also covered: fixed in the 6.18.y series since 6.18.64 (commit 046f0b83f18c6313f63419517bb4185e3e0d1a6e — primary source Greg Kroah-Hartman linux-cve-announce 2026-11-20, cross-verified in kernel.org ChangeLog-6.18.64; erratum rev. 5.1 — the rev. 5 claim that the mitigation was absent from 6.18.66 was wrong; see SECURITY_ADVISORIES.md §3).
