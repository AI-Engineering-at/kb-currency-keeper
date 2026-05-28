# kb-currency-keeper

> Continuous Aktualitäts-/Memory-Keeper für ~/kb/: stand-vs-mtime-Drift, raw→wiki-Compile-Backlog, MEMORY.md-Index-Diff, Plan-Aktualität (M40 Bauteil #86).

**Stand:** 2026-05-28
**Status:** Bauteil-Mac (Reife-5), LIVE launchd (daily 05:00 nach kb-lint)
**Bauteil-ID:** #86 (M40 Reife-5)
**Auftrag:** Joe-Direktive 2026-05-28 — „ein 3ter sollte eigentlich ständig laufen der unsere wiki/raw uns so laut plan aktuell hält und sie um das memory kümmert! alles dokumentieren."

## Zweck

`kb_currency_keeper.py` hält die ~/kb-Wissensbasis **aktuell** — der dritte
periodische Keeper neben kb-lint (#79, Health/Frontmatter/PII) und kb-compile.
Vier Kern-Checks:

1. **CHECK-S** `stand_vs_mtime` — SSOT-Files deren Inhalt jünger ist als ihr
   `stand:`-Frontmatter-Datum (M119-Drift). **Tier-1-fixbar** (stand-Bump).
2. **CHECK-B** `raw_wiki_backlog` — neue raw/-Belege ohne wiki-Verarbeitung
   (kb-compile-Trigger). Aggregierter Backlog-Count + Detail-Sample.
3. **CHECK-M** `memory_index_diff` — MEMORY.md-Index vs memory/-Files
   (verwaiste Index-Einträge / unindexierte Files).
4. **CHECK-P** `plan_currency` — ROADMAP.md + projects/*.md stand-Datum-Alter.

## Abgrenzung zu kb-lint (#79) — KEINE Duplikation (M55)

| Tool | Domäne |
|------|--------|
| **kb-lint** | Frontmatter-Vollständigkeit (Kat A), Cross-Ref-Brüche (Kat C), PII (Kat B), stale `review-due` (Kat F) |
| **kb-currency-keeper** | Aktualität (stand vs mtime), raw→wiki-Compile-Backlog, MEMORY.md-Index-Diff, Plan/ROADMAP-Alter |

kb-lint prüft **Struktur/Hygiene**, currency-keeper prüft **Aktualität/Pflege**.

## Quick Start

```bash
# stdlib-only — kein requirements.txt
git clone https://github.com/AI-Engineering-at/kb-currency-keeper.git
cd kb-currency-keeper

pytest tests/ -v

# Read-only Lauf (Default)
python3 src/kb_currency_keeper.py --markdown

# Tier-1 Auto-Fix (stand-Datum-Bump) — opt-in, mit Action-Log (A52)
python3 src/kb_currency_keeper.py --fix --markdown
```

## Tier-Modell (auto-remediation-tiers)

- **Tier 1** (atomar reversibel, auto-fix): NUR `stand:`-Datum-Bump auf
  mtime-Datum, NUR mit `--fix`, mit Action-Log + Read-back-Verify. Default OFF.
- **Tier 2/3** (Compile-Welle, Memory-Edits): nie autonom — Report-only +
  Joe-Approval-Queue.

Der launchd-Cron läuft **read-only** (kein `--fix`) bis zur 90-Tage-Audit-
Schwelle (auto-remediation-controller-Doktrin, SOTA raw/49).

## Compliance & Doctrine

- **A33 (KEIN-MOCK):** fehlende Files / leeres ~/kb → leeres Result + ehrliche
  Errors-Liste, NIE hardcoded Fake-Findings.
- **A52 (ActionLogger):** jeder Tier-1-Auto-Fix via `action_log_writer.py`
  (SHA-256 Hash-Chain, append-only). Kein Fix ohne Log.
- **ISC2-CC:** read-only Default (Confidentiality/Integrity preserved);
  `--fix` ist Integrity-Mutation → Action-Log = TOM-Nachweis (DSGVO Art. 32).
- **M119:** Authoring-Datum aus raw-Filename-Prefix statt mtime (robust gegen
  Bulk-Filesystem-Ops, die mtime gleichzeitig anheben).

## Cross-Reference

- Bauteil-Inventar: `kb/ops/BAUTEILE-INVENTAR.md` (Eintrag #86)
- Build-Beleg (raw): `kb/raw/2026-05-28-w90-c-kb-currency-keeper-bauteil.md`
- Skill-Definition: `kb/ops/skills-agents/defs/kb-currency-keeper.md`
- Pattern-Vorbild: `code-aie/kb-lint/` (#79)
- Action-Log-Lib: `code-aie/aie-action-log-writer/` (#77, A52)

## License

MIT — see [LICENSE](LICENSE).
