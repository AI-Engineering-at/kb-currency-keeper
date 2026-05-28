#!/usr/bin/env python3
"""kb_currency_keeper.py — Continuous Aktualitäts-/Memory-Keeper für ~/kb/.

Bauteil #86 (W90-C). SSOT: ~/kb/ops/skills-agents/defs/kb-currency-keeper.md.
Joe-Direktive 2026-05-28: "ein 3ter sollte eigentlich ständig laufen der
unsere wiki/raw uns so laut plan aktuell hält und sie um das memory kümmert!"

ABGRENZUNG zu kb-lint (#79) — KEINE Duplikation (M55):
- kb-lint  = Frontmatter-Vollständigkeit (Kat A), Cross-Ref-Brüche (Kat C),
             PII (Kat B), stale `review-due` (Kat F).
- currency = Aktualität (stand-Datum vs mtime), raw→wiki-Compile-Backlog,
             MEMORY.md-Index-Diff, Plan/ROADMAP-stand-Datum-Alter.

Vier Kern-Checks (Joe-Auftrag):
  1. CHECK-S  stand_vs_mtime   — SSOT-Files deren Inhalt jünger ist als
                                 ihr `stand:`-Frontmatter-Datum (M119-Drift).
  2. CHECK-B  raw_wiki_backlog — neue raw/-Belege ohne wiki-Verarbeitung
                                 (kb-compile-Trigger).
  3. CHECK-M  memory_index_diff — MEMORY.md-Index vs vorhandene memory/-Files
                                 (verwaiste Einträge / unindexierte Files).
  4. CHECK-P  plan_currency     — ROADMAP.md + projects/*.md stand-Datum-Alter.

Tier-Modell (auto-remediation-tiers):
- Tier 1 (atomar reversibel, auto-fix): NUR `stand:`-Datum-Bump auf
  mtime-Datum, NUR mit --fix-Flag, mit Action-Log + Read-back. Default OFF.
- Tier 2/3: nie autonom — Report + Joe-Approval-Queue.

Anti-Pattern-Vakzinen:
- A33 KEIN-MOCK: fehlende Files / leeres ~/kb → leeres Result + ehrliche
  Errors-Liste, NIE hardcoded Fake-Findings.
- A52 ActionLogger: jeder Tier-1-Auto-Fix via aie-action-log-writer
  (hash-chained, append-only). Kein Fix ohne Log.
- Regel 5 (Aufräumen): tempdir-Tests räumen ihr eigenes tmp.
- ISC2 CC: read-only Default (Confidentiality/Integrity preserved);
  --fix ist Integrity-Mutation → Action-Log = TOM-Nachweis (DSGVO Art. 32).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

# ---------------- Konstanten ----------------

# SSOT-Steuer-Files (Top-Level) deren stand-Datum gepflegt sein muss.
SSOT_TOPLEVEL = (
    "ROADMAP.md",
    "STATE.md",
    "MAP.md",
    "NORDSTERN.md",
    "INDEX.md",
    "RECONCILIATION.md",
)

# Subdirs, deren *.md ein stand-Datum tragen sollten (Plan-Aktualität).
PLAN_SCAN_DIRS = ("projects",)

# stand-Datum-Alter-Schwellen (Tage) für Plan-Currency-Severity.
PLAN_STALE_WARN_DAYS = 30
PLAN_STALE_HIGH_DAYS = 90

# raw→wiki-Backlog: nur raw-Files der letzten N Tage prüfen.
# 7d = aktionierbares Tages-Delta-Fenster für den täglichen Cron-Lauf.
RAW_REF_LOOKBACK_DAYS = 7
# Max. Einzel-Findings im Backlog-Detail (Rest wird aggregiert gemeldet).
RAW_BACKLOG_DETAIL_CAP = 15

# Frontmatter stand-Pattern
STAND_RE = re.compile(r"^\s*stand\s*:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})", re.MULTILINE)
# raw/NN oder raw/2026-05-28-... Referenzen in wiki-Texten
RAW_NUM_RE = re.compile(r"raw/(\d{1,4})\b")
RAW_DATED_RE = re.compile(r"(\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9\-]*)")
# Dated-Prefix einer raw-Datei (Authoring-Datum-Signal, robust gg. Bulk-mtime)
RAW_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

# MEMORY.md-Index-Link-Pattern: [Title](feedback_foo.md) oder (project_bar.md)
MEMORY_LINK_RE = re.compile(r"\(([a-zA-Z0-9_\-]+\.md)\)")


# ---------------- Datenmodell ----------------

@dataclass
class Finding:
    check: str          # S | B | M | P
    klasse: str         # maschinen-lesbare Klasse
    path: str
    detail: str
    severity: str = "info"   # info | low | mid | high | critical
    fixable_tier1: bool = False
    fix_proposal: Optional[str] = None


@dataclass
class CurrencyReport:
    started: str
    kb_root: str
    today: str
    check_s: List[Finding] = field(default_factory=list)  # stand-vs-mtime
    check_b: List[Finding] = field(default_factory=list)  # raw-wiki-backlog
    check_m: List[Finding] = field(default_factory=list)  # memory-index-diff
    check_p: List[Finding] = field(default_factory=list)  # plan-currency
    fixes_applied: List[dict] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def all_findings(self) -> List[Finding]:
        return self.check_s + self.check_b + self.check_m + self.check_p

    def total(self) -> int:
        return len(self.all_findings())

    def severity_counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for f in self.all_findings():
            out[f.severity] = out.get(f.severity, 0) + 1
        return out

    def to_dict(self) -> dict:
        return {
            "started": self.started,
            "kb_root": self.kb_root,
            "today": self.today,
            "total_findings": self.total(),
            "severity_counts": self.severity_counts(),
            "check_s_stand_vs_mtime": [asdict(f) for f in self.check_s],
            "check_b_raw_wiki_backlog": [asdict(f) for f in self.check_b],
            "check_m_memory_index_diff": [asdict(f) for f in self.check_m],
            "check_p_plan_currency": [asdict(f) for f in self.check_p],
            "fixes_applied": self.fixes_applied,
            "errors": self.errors,
        }


# ---------------- Helfer (pure) ----------------

def parse_stand_date(text: str) -> Optional[date]:
    """Extrahiert das erste `stand: YYYY-MM-DD` aus Frontmatter/Text."""
    m = STAND_RE.search(text)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def mtime_date(p: Path) -> date:
    """Mtime als date (lokale Zeit)."""
    return datetime.fromtimestamp(p.stat().st_mtime).date()


def days_between(earlier: date, later: date) -> int:
    return (later - earlier).days


def raw_authoring_date(md: Path) -> date:
    """Authoring-Datum eines raw/-Files.

    Bevorzugt das dated Filename-Prefix (`2026-05-28-...`) — robust gegen
    Bulk-Filesystem-Ops (git checkout/restore, classification-sweep) die
    mtime aller Legacy-Files gleichzeitig anheben (M119-Lektion). Fällt
    auf mtime nur zurück, wenn kein Datums-Prefix vorhanden ist.
    """
    m = RAW_DATE_PREFIX_RE.match(md.stem)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    return mtime_date(md)


# ---------------- CHECK-S — stand-vs-mtime ----------------

def check_stand_vs_mtime(
    kb_root: Path,
    toplevel: Iterable[str] = SSOT_TOPLEVEL,
    today: Optional[date] = None,
) -> List[Finding]:
    """SSOT-File: mtime-Datum > stand-Datum → Inhalt geändert, stand veraltet.

    Tier-1-fixable: nur das stand-Datum auf mtime-Datum heben (atomar
    reversibel via Action-Log before/after-Hash).
    """
    if today is None:
        today = date.today()
    findings: List[Finding] = []
    for name in toplevel:
        p = kb_root / name
        if not p.exists():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            findings.append(Finding("S", "read_error", str(p), str(exc), "high"))
            continue
        stand = parse_stand_date(text)
        if stand is None:
            findings.append(
                Finding(
                    "S", "no_stand_field", str(p),
                    "kein stand:-Frontmatter-Datum (kb-lint-Domäne; hier nur Hinweis)",
                    "low",
                )
            )
            continue
        m_date = mtime_date(p)
        drift = days_between(stand, m_date)
        if drift > 0:
            sev = "high" if drift >= 7 else "mid"
            findings.append(
                Finding(
                    "S", "stand_behind_mtime", str(p),
                    f"stand={stand.isoformat()} aber mtime={m_date.isoformat()} "
                    f"(+{drift}d Inhalts-Drift)",
                    sev,
                    fixable_tier1=True,
                    fix_proposal=f"stand: {stand.isoformat()} -> stand: {m_date.isoformat()}",
                )
            )
    return findings


# ---------------- CHECK-B — raw→wiki-Backlog ----------------

def _collect_wiki_text(kb_root: Path) -> str:
    """Konkateniert allen wiki/*.md-Text für Referenz-Suche (read-only)."""
    wiki = kb_root / "wiki"
    if not wiki.exists():
        return ""
    parts: List[str] = []
    for md in wiki.rglob("*.md"):
        try:
            parts.append(md.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(parts)


def _raw_processed_tokens(wiki_text: str) -> Tuple[set, set]:
    """Liefert (Menge referenzierter raw-Nummern, Menge referenzierter dated-Stems)."""
    nums = set(RAW_NUM_RE.findall(wiki_text))
    dated = set(RAW_DATED_RE.findall(wiki_text))
    return nums, dated


def check_raw_wiki_backlog(
    kb_root: Path,
    lookback_days: int = RAW_REF_LOOKBACK_DAYS,
    today: Optional[date] = None,
    detail_cap: int = RAW_BACKLOG_DETAIL_CAP,
) -> List[Finding]:
    """Neue raw/-Belege (letzte N Tage) die in keiner wiki/-Seite referenziert
    sind → Compile-Backlog (kb-compile-Trigger). Read-only.

    Nur dated raw-Files (`YYYY-MM-DD-...`, aktuelle Namens-Konvention) werden
    geprüft. Authoring-Datum kommt aus dem Filename-Prefix (robust gegen
    Bulk-mtime-Anhebung durch git/sweep, M119). Rein-nummerierte Legacy-Files
    (raw/23-...) sind Vor-Konventions-Belege und werden nicht als Backlog
    geführt — sie haben kein zuverlässiges Authoring-Datum.
    """
    if today is None:
        today = date.today()
    raw_dir = kb_root / "raw"
    if not raw_dir.exists():
        return []
    wiki_text = _collect_wiki_text(kb_root)
    ref_nums, ref_dated = _raw_processed_tokens(wiki_text)
    findings: List[Finding] = []
    backlog_count = 0
    for md in sorted(raw_dir.glob("*.md")):
        stem = md.stem
        # Nur dated-Konventions-Files prüfen.
        if not RAW_DATE_PREFIX_RE.match(stem):
            continue
        try:
            a_date = raw_authoring_date(md)
        except OSError:
            continue
        if days_between(a_date, today) > lookback_days:
            continue
        dated_match = RAW_DATED_RE.match(stem)
        referenced = False
        if dated_match and dated_match.group(1) in ref_dated:
            referenced = True
        # auch Substring-Match des vollen Stems (kürzere wiki-Verweise)
        if not referenced and stem in wiki_text:
            referenced = True
        if not referenced:
            backlog_count += 1
            if len([f for f in findings if f.klasse == "raw_not_compiled"]) < detail_cap:
                findings.append(
                    Finding(
                        "B", "raw_not_compiled", str(md),
                        f"raw-Beleg (authored {a_date.isoformat()}) ohne wiki-Referenz "
                        f"(Compile-Backlog)",
                        "mid",
                        fixable_tier1=False,
                        fix_proposal="kb-compile-Lauf für diese raw-Datei (Tier-2, Joe-Queue)",
                    )
                )
    if backlog_count >= 10:
        findings.append(
            Finding(
                "B", "backlog_high", str(raw_dir),
                f"{backlog_count} unverarbeitete raw-Belege in letzten "
                f"{lookback_days}d (Detail gekappt auf {detail_cap}) — kb-compile-Welle fällig",
                "high",
            )
        )
    return findings


# ---------------- CHECK-M — MEMORY.md-Index-Diff ----------------

def check_memory_index_diff(memory_dir: Path) -> List[Finding]:
    """MEMORY.md-Index vs tatsächliche memory/-Files.

    - orphan_index_entry: Index verweist auf File, das nicht existiert.
    - unindexed_memory_file: feedback_*/project_*-File ohne Index-Eintrag.
    Read-only.
    """
    findings: List[Finding] = []
    index = memory_dir / "MEMORY.md"
    if not index.exists():
        findings.append(
            Finding("M", "no_memory_index", str(index),
                    "MEMORY.md nicht gefunden", "high")
        )
        return findings
    try:
        text = index.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        findings.append(Finding("M", "read_error", str(index), str(exc), "high"))
        return findings

    linked = set(MEMORY_LINK_RE.findall(text))
    # Forward: jeder verlinkte File muss existieren.
    for link in sorted(linked):
        if not (memory_dir / link).exists():
            findings.append(
                Finding(
                    "M", "orphan_index_entry", str(index),
                    f"Index verlinkt '{link}', Datei fehlt im memory/-Verzeichnis",
                    "high",
                    fixable_tier1=False,
                    fix_proposal=f"Index-Eintrag '{link}' entfernen ODER File anlegen (Tier-2)",
                )
            )
    # Reverse: jeder feedback_*/project_*-File muss im Index stehen.
    for mf in sorted(memory_dir.glob("*.md")):
        if mf.name == "MEMORY.md":
            continue
        if not (mf.name.startswith("feedback_") or mf.name.startswith("project_")):
            continue
        if mf.name not in linked:
            findings.append(
                Finding(
                    "M", "unindexed_memory_file", str(mf),
                    f"memory-File '{mf.name}' fehlt im MEMORY.md-Index",
                    "mid",
                    fixable_tier1=False,
                    fix_proposal=f"Index-Zeile für '{mf.name}' in MEMORY.md ergänzen (Tier-2)",
                )
            )
    return findings


# ---------------- CHECK-P — Plan-Currency ----------------

def check_plan_currency(
    kb_root: Path,
    scan_dirs: Iterable[str] = PLAN_SCAN_DIRS,
    today: Optional[date] = None,
    warn_days: int = PLAN_STALE_WARN_DAYS,
    high_days: int = PLAN_STALE_HIGH_DAYS,
) -> List[Finding]:
    """ROADMAP.md + projects/*.md stand-Datum-Alter.

    Alte Plan-Dokumente (stand-Datum weit in der Vergangenheit) sind
    Aktualitäts-Drift. Read-only.
    """
    if today is None:
        today = date.today()
    findings: List[Finding] = []

    targets: List[Path] = []
    roadmap = kb_root / "ROADMAP.md"
    if roadmap.exists():
        targets.append(roadmap)
    for sub in scan_dirs:
        base = kb_root / sub
        if base.exists():
            targets.extend(sorted(base.glob("*.md")))

    for p in targets:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            findings.append(Finding("P", "read_error", str(p), str(exc), "high"))
            continue
        stand = parse_stand_date(text)
        if stand is None:
            findings.append(
                Finding(
                    "P", "plan_no_stand", str(p),
                    "Plan-Dokument ohne stand:-Datum", "low",
                )
            )
            continue
        age = days_between(stand, today)
        if age >= high_days:
            findings.append(
                Finding(
                    "P", "plan_stale_high", str(p),
                    f"stand={stand.isoformat()} ({age}d alt, >= {high_days}d) "
                    f"— Plan-Review fällig",
                    "high",
                )
            )
        elif age >= warn_days:
            findings.append(
                Finding(
                    "P", "plan_stale_warn", str(p),
                    f"stand={stand.isoformat()} ({age}d alt, >= {warn_days}d)",
                    "mid",
                )
            )
    return findings


# ---------------- Tier-1 Auto-Fix (stand-Datum-Bump) ----------------

def apply_stand_fix(
    p: Path,
    new_date: date,
) -> Tuple[bool, str, Optional[str], Optional[str]]:
    """Hebt das erste `stand:`-Datum in p auf new_date.

    Returns (success, message, before_hash, after_hash).
    Atomar reversibel (nur das stand-Datum, eine Zeile). Hash via stdlib.
    """
    import hashlib

    if not p.exists():
        return False, f"file not found: {p}", None, None
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"read error: {exc}", None, None
    before_hash = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    m = STAND_RE.search(text)
    if not m:
        return False, "no stand: field to fix", before_hash, None
    old_line = m.group(0)
    new_line = re.sub(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", new_date.isoformat(), old_line, count=1
    )
    if old_line == new_line:
        return False, "stand already current", before_hash, before_hash
    new_text = text[: m.start()] + new_line + text[m.end():]
    try:
        p.write_text(new_text, encoding="utf-8")
    except OSError as exc:
        return False, f"write error: {exc}", before_hash, None
    after_hash = "sha256:" + hashlib.sha256(new_text.encode("utf-8")).hexdigest()
    # Read-back verify
    rb = p.read_text(encoding="utf-8")
    rb_hash = "sha256:" + hashlib.sha256(rb.encode("utf-8")).hexdigest()
    if rb_hash != after_hash:
        return False, "read-back hash mismatch (rollback advised)", before_hash, after_hash
    return True, f"stand bumped to {new_date.isoformat()}", before_hash, after_hash


# ---------------- Runner ----------------

def run_currency(
    kb_root: Path,
    memory_dir: Optional[Path] = None,
    today: Optional[date] = None,
) -> CurrencyReport:
    if today is None:
        today = date.today()
    report = CurrencyReport(
        started=datetime.now().isoformat(timespec="seconds"),
        kb_root=str(kb_root),
        today=today.isoformat(),
    )
    if not kb_root.exists():
        report.errors.append(f"kb_root not found: {kb_root}")
        return report
    try:
        report.check_s = check_stand_vs_mtime(kb_root, today=today)
        report.check_b = check_raw_wiki_backlog(kb_root, today=today)
        if memory_dir is not None and memory_dir.exists():
            report.check_m = check_memory_index_diff(memory_dir)
        elif memory_dir is not None:
            report.errors.append(f"memory_dir not found: {memory_dir}")
        report.check_p = check_plan_currency(kb_root, today=today)
    except Exception as exc:  # noqa: BLE001
        report.errors.append(f"runner-exception: {type(exc).__name__}: {exc}")
    return report


def apply_tier1_fixes(
    report: CurrencyReport,
    today: Optional[date] = None,
    logger=None,
) -> None:
    """Wendet Tier-1-Auto-Fixes an (nur stand-Datum-Bump). Mutiert report.

    logger: optionaler ActionLogger (A52). Wenn None: Fix wird angewandt
    aber NICHT geloggt → daher im CLI nur erlaubt wenn logger verfügbar.
    """
    if today is None:
        today = date.today()
    for f in report.check_s:
        if not f.fixable_tier1 or f.klasse != "stand_behind_mtime":
            continue
        p = Path(f.path)
        new_date = mtime_date(p)
        ok, msg, before_h, after_h = apply_stand_fix(p, new_date)
        fix_record = {
            "path": f.path,
            "klasse": f.klasse,
            "success": ok,
            "message": msg,
            "before_hash": before_h,
            "after_hash": after_h,
        }
        report.fixes_applied.append(fix_record)
        if logger is not None:
            logger.log(
                action="kb_currency_keeper.stand_bump",
                target=f.path,
                classification="tier1",
                success=ok,
                params={"new_stand": new_date.isoformat(), "message": msg},
                before_hash=before_h,
                after_hash=after_h,
                error=None if ok else msg,
                human_review=False,
            )


# ---------------- Output-Formatter ----------------

def format_markdown(report: CurrencyReport) -> str:
    sev = report.severity_counts()
    sev_str = ", ".join(f"{k}={v}" for k, v in sorted(sev.items())) or "keine"
    lines = [
        f"# kb-currency-keeper-Lauf {report.started}",
        "",
        f"- kb_root: `{report.kb_root}`",
        f"- today: {report.today}",
        f"- total findings: {report.total()} ({sev_str})",
        f"- fixes applied: {len(report.fixes_applied)}",
        "",
    ]
    sections = [
        ("s", "CHECK-S — stand-Datum vs mtime-Drift (M119)"),
        ("b", "CHECK-B — raw→wiki Compile-Backlog"),
        ("m", "CHECK-M — MEMORY.md-Index-Diff"),
        ("p", "CHECK-P — Plan/ROADMAP-Aktualität"),
    ]
    for code, title in sections:
        items = getattr(report, f"check_{code}")
        lines.append(f"## {title}")
        if not items:
            lines.append("- (keine Befunde)")
        else:
            for f in items:
                fix = (
                    f" | FIX-T1: {f.fix_proposal}"
                    if f.fixable_tier1 and f.fix_proposal else ""
                )
                lines.append(
                    f"- [{f.severity}] ({f.klasse}) `{f.path}` — {f.detail}{fix}"
                )
        lines.append("")
    if report.fixes_applied:
        lines.append("## Tier-1 Auto-Fixes (Action-Log-protokolliert)")
        for fx in report.fixes_applied:
            status = "OK" if fx["success"] else "FAIL"
            lines.append(f"- [{status}] `{fx['path']}` — {fx['message']}")
        lines.append("")
    if report.errors:
        lines.append("## Runner-Errors")
        for err in report.errors:
            lines.append(f"- {err}")
        lines.append("")
    # Joe-Approval-Queue (Tier-2-Findings, nicht auto-fixbar, severity >= mid)
    queue = [
        f for f in report.all_findings()
        if not f.fixable_tier1 and f.severity in ("mid", "high", "critical")
    ]
    if queue:
        lines.append("## Joe-Approval-Queue (Tier-2, nicht autonom)")
        for f in queue:
            prop = f.fix_proposal or "Sichtung"
            lines.append(f"- [{f.severity}] `{f.path}` — {prop}")
        lines.append("")
    return "\n".join(lines)


# ---------------- CLI ----------------

DEFAULT_MEMORY_DIR = (
    Path.home() / ".claude" / "projects" / "-Users-mackbook-Claude" / "memory"
)


def _load_action_logger():
    """Lazy-Import des A52 ActionLogger. Returns instance or None."""
    alw_src = Path.home() / "code-aie" / "aie-action-log-writer" / "src"
    if not (alw_src / "action_log_writer.py").exists():
        return None
    sys.path.insert(0, str(alw_src))
    try:
        from action_log_writer import ActionLogger  # noqa: E402
    except ImportError:
        return None
    return ActionLogger(agent_id="kb-currency-keeper", role="tool")


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="kb-currency-keeper",
        description="Continuous Aktualitäts-/Memory-Keeper für ~/kb/ (Bauteil #86).",
    )
    p.add_argument("--kb-root", default=str(Path.home() / "kb"))
    p.add_argument("--memory-dir", default=str(DEFAULT_MEMORY_DIR))
    p.add_argument("--markdown", action="store_true", help="Markdown statt JSON.")
    p.add_argument("--output", help="Datei (default: stdout).")
    p.add_argument(
        "--fix", action="store_true",
        help="Tier-1 Auto-Fix (stand-Datum-Bump) anwenden + Action-Log. "
             "Default OFF (read-only). Benötigt ActionLogger (A52).",
    )
    p.add_argument(
        "--cron", action="store_true",
        help="Cron-Modus: Exit 0 wenn Report erfolgreich erzeugt (Findings "
             "sind normaler Output, kein Prozess-Fehler). Nur echte Runner-"
             "Errors → Exit 2. Für launchd-LastExitStatus=0-Semantik.",
    )
    args = p.parse_args(argv)

    kb_root = Path(args.kb_root).expanduser()
    memory_dir = Path(args.memory_dir).expanduser() if args.memory_dir else None
    report = run_currency(kb_root, memory_dir=memory_dir)

    if args.fix:
        logger = _load_action_logger()
        if logger is None:
            report.errors.append(
                "--fix angefordert, aber ActionLogger (A52) nicht ladbar — "
                "KEIN Fix angewandt (A52-Pflicht: kein autonomer Fix ohne Log)."
            )
        else:
            apply_tier1_fixes(report, logger=logger)
            # Re-Run CHECK-S um gefixte Drifts zu entfernen (Read-back-Verify)
            report.check_s = check_stand_vs_mtime(kb_root)

    out = format_markdown(report) if args.markdown else json.dumps(
        report.to_dict(), indent=2, ensure_ascii=False
    )
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
    else:
        print(out)

    if report.errors:
        return 2
    if args.cron:
        return 0  # Report erfolgreich erzeugt; Findings != Prozess-Fehler.
    if report.total() > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
