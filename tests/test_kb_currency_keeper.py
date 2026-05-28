"""Unit-Tests für kb_currency_keeper (Bauteil #86, W90-C).

Pure-function-Tests pro CHECK + Runner + Tier-1-Fix + Backwards-Compat-
Run gegen echtes ~/kb/. Anti-Pattern A33: keine Mocks außerhalb tempdir.
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import kb_currency_keeper as kck  # noqa: E402


# ---------------- Fixtures ----------------

@pytest.fixture()
def kb_tmp(tmp_path: Path) -> Path:
    for sub in ("projects", "wiki", "raw"):
        (tmp_path / sub).mkdir()
    return tmp_path


def _write(p: Path, content: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _set_mtime(p: Path, d: date) -> None:
    import os
    import time
    ts = time.mktime(d.timetuple())
    os.utime(p, (ts, ts))


# ---------------- parse_stand_date ----------------

def test_parse_stand_date_found():
    text = "---\nstand: 2026-05-27\nmutability: append-only\n---\n# Body"
    assert kck.parse_stand_date(text) == date(2026, 5, 27)


def test_parse_stand_date_missing_returns_none():
    assert kck.parse_stand_date("# no frontmatter\nbody") is None


def test_parse_stand_date_malformed_returns_none():
    assert kck.parse_stand_date("---\nstand: not-a-date\n---") is None


# ---------------- CHECK-S — stand-vs-mtime ----------------

def test_check_s_stand_behind_mtime(kb_tmp: Path):
    roadmap = kb_tmp / "ROADMAP.md"
    _write(roadmap, "---\nstand: 2026-05-01\n---\n# Plan")
    _set_mtime(roadmap, date(2026, 5, 28))
    findings = kck.check_stand_vs_mtime(
        kb_tmp, toplevel=("ROADMAP.md",), today=date(2026, 5, 28)
    )
    assert len(findings) == 1
    assert findings[0].klasse == "stand_behind_mtime"
    assert findings[0].fixable_tier1 is True
    assert findings[0].severity == "high"  # 27d drift >= 7


def test_check_s_current_passes(kb_tmp: Path):
    roadmap = kb_tmp / "ROADMAP.md"
    _write(roadmap, "---\nstand: 2026-05-28\n---\n# Plan")
    _set_mtime(roadmap, date(2026, 5, 28))
    findings = kck.check_stand_vs_mtime(
        kb_tmp, toplevel=("ROADMAP.md",), today=date(2026, 5, 28)
    )
    assert findings == []


def test_check_s_no_stand_field(kb_tmp: Path):
    roadmap = kb_tmp / "ROADMAP.md"
    _write(roadmap, "# Plan no frontmatter")
    findings = kck.check_stand_vs_mtime(kb_tmp, toplevel=("ROADMAP.md",))
    assert len(findings) == 1
    assert findings[0].klasse == "no_stand_field"


# ---------------- CHECK-B — raw→wiki-Backlog ----------------

def test_check_b_unprocessed_raw(kb_tmp: Path):
    raw_file = kb_tmp / "raw" / "2026-05-28-w90-c-test-beleg.md"
    _write(raw_file, "# Beleg")
    _set_mtime(raw_file, date(2026, 5, 28))
    # wiki references nothing
    _write(kb_tmp / "wiki" / "INDEX.md", "# Index of nothing")
    findings = kck.check_raw_wiki_backlog(kb_tmp, today=date(2026, 5, 28))
    assert any(f.klasse == "raw_not_compiled" for f in findings)


def test_check_b_referenced_raw_passes(kb_tmp: Path):
    raw_file = kb_tmp / "raw" / "2026-05-28-w90-c-test-beleg.md"
    _write(raw_file, "# Beleg")
    _set_mtime(raw_file, date(2026, 5, 28))
    _write(
        kb_tmp / "wiki" / "concepts" / "topic.md",
        "Synthese aus 2026-05-28-w90-c-test-beleg siehe dort.",
    )
    findings = kck.check_raw_wiki_backlog(kb_tmp, today=date(2026, 5, 28))
    assert not any(f.klasse == "raw_not_compiled" for f in findings)


def test_check_b_old_raw_ignored(kb_tmp: Path):
    raw_file = kb_tmp / "raw" / "2026-04-01-old-beleg.md"
    _write(raw_file, "# Alt")
    _set_mtime(raw_file, date(2026, 4, 1))  # >14d before today
    _write(kb_tmp / "wiki" / "INDEX.md", "# nichts")
    findings = kck.check_raw_wiki_backlog(kb_tmp, today=date(2026, 5, 28))
    assert not any(f.klasse == "raw_not_compiled" for f in findings)


# ---------------- CHECK-M — MEMORY.md-Index-Diff ----------------

def test_check_m_orphan_index_entry(tmp_path: Path):
    mem = tmp_path / "memory"
    mem.mkdir()
    _write(mem / "MEMORY.md", "# Index\n- [Foo](feedback_ghost.md) — desc")
    findings = kck.check_memory_index_diff(mem)
    assert any(f.klasse == "orphan_index_entry" for f in findings)


def test_check_m_unindexed_file(tmp_path: Path):
    mem = tmp_path / "memory"
    mem.mkdir()
    _write(mem / "MEMORY.md", "# Index\n(no links here)")
    _write(mem / "feedback_orphan.md", "# orphan content")
    findings = kck.check_memory_index_diff(mem)
    assert any(
        f.klasse == "unindexed_memory_file" and "feedback_orphan.md" in f.detail
        for f in findings
    )


def test_check_m_clean(tmp_path: Path):
    mem = tmp_path / "memory"
    mem.mkdir()
    _write(mem / "feedback_real.md", "# real")
    _write(mem / "MEMORY.md", "# Index\n- [Real](feedback_real.md) — desc")
    findings = kck.check_memory_index_diff(mem)
    assert findings == []


def test_check_m_no_index(tmp_path: Path):
    mem = tmp_path / "memory"
    mem.mkdir()
    findings = kck.check_memory_index_diff(mem)
    assert len(findings) == 1 and findings[0].klasse == "no_memory_index"


# ---------------- CHECK-P — Plan-Currency ----------------

def test_check_p_stale_high(kb_tmp: Path):
    _write(kb_tmp / "ROADMAP.md", "---\nstand: 2026-01-01\n---\n# Plan")
    findings = kck.check_plan_currency(kb_tmp, today=date(2026, 5, 28))
    assert any(f.klasse == "plan_stale_high" for f in findings)


def test_check_p_fresh_passes(kb_tmp: Path):
    _write(kb_tmp / "ROADMAP.md", "---\nstand: 2026-05-25\n---\n# Plan")
    findings = kck.check_plan_currency(kb_tmp, today=date(2026, 5, 28))
    assert findings == []


def test_check_p_warn(kb_tmp: Path):
    _write(
        kb_tmp / "projects" / "proj.md",
        "---\nstand: 2026-04-20\n---\n# Proj",
    )
    findings = kck.check_plan_currency(kb_tmp, today=date(2026, 5, 28))
    assert any(f.klasse == "plan_stale_warn" for f in findings)


# ---------------- Tier-1 Auto-Fix ----------------

def test_apply_stand_fix_bumps_date(kb_tmp: Path):
    p = kb_tmp / "ROADMAP.md"
    _write(p, "---\nstand: 2026-05-01\nmutability: append-only\n---\n# Plan")
    ok, msg, before_h, after_h = kck.apply_stand_fix(p, date(2026, 5, 28))
    assert ok is True
    assert before_h != after_h
    assert "stand: 2026-05-28" in p.read_text()
    # Other fields untouched
    assert "mutability: append-only" in p.read_text()


def test_apply_stand_fix_no_field(kb_tmp: Path):
    p = kb_tmp / "ROADMAP.md"
    _write(p, "# no frontmatter")
    ok, msg, before_h, after_h = kck.apply_stand_fix(p, date(2026, 5, 28))
    assert ok is False
    assert "no stand" in msg


def test_apply_tier1_fixes_records(kb_tmp: Path):
    p = kb_tmp / "ROADMAP.md"
    _write(p, "---\nstand: 2026-05-01\n---\n# Plan")
    _set_mtime(p, date(2026, 5, 28))
    report = kck.run_currency(kb_tmp, today=date(2026, 5, 28))
    # Inject only the ROADMAP finding to keep test deterministic
    report.check_s = kck.check_stand_vs_mtime(
        kb_tmp, toplevel=("ROADMAP.md",), today=date(2026, 5, 28)
    )
    kck.apply_tier1_fixes(report, today=date(2026, 5, 28), logger=None)
    assert len(report.fixes_applied) == 1
    assert report.fixes_applied[0]["success"] is True


# ---------------- Runner + Formatter ----------------

def test_run_currency_missing_root_records_error(tmp_path: Path):
    report = kck.run_currency(tmp_path / "ghost")
    assert report.errors
    assert "not found" in report.errors[0]


def test_format_markdown_has_sections(kb_tmp: Path):
    report = kck.run_currency(kb_tmp, today=date(2026, 5, 28))
    md = kck.format_markdown(report)
    for label in ("CHECK-S", "CHECK-B", "CHECK-M", "CHECK-P"):
        assert label in md


def test_to_dict_structure(kb_tmp: Path):
    report = kck.run_currency(kb_tmp, today=date(2026, 5, 28))
    d = report.to_dict()
    assert d["kb_root"] == str(kb_tmp)
    assert "check_s_stand_vs_mtime" in d
    assert "severity_counts" in d


# ---------------- CLI ----------------

def test_cli_json_output(kb_tmp: Path, capsys):
    rc = kck.main(["--kb-root", str(kb_tmp), "--memory-dir", str(kb_tmp / "nomem")])
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["kb_root"] == str(kb_tmp)
    # memory-dir missing → error → rc 2
    assert rc == 2


def test_cli_markdown_clean(kb_tmp: Path, capsys):
    # No findings, no memory-dir arg pointing to existing → use kb_tmp itself
    rc = kck.main(["--kb-root", str(kb_tmp), "--memory-dir", str(kb_tmp), "--markdown"])
    captured = capsys.readouterr()
    assert "# kb-currency-keeper-Lauf" in captured.out


def test_cli_cron_exit_zero_on_findings(kb_tmp: Path, capsys):
    """--cron: Findings → Exit 0 (Report erzeugt, kein Prozess-Fehler)."""
    roadmap = kb_tmp / "ROADMAP.md"
    _write(roadmap, "---\nstand: 2026-05-01\n---\n# Plan")
    _set_mtime(roadmap, date.today())
    rc = kck.main(
        ["--kb-root", str(kb_tmp), "--memory-dir", str(kb_tmp), "--cron"]
    )
    capsys.readouterr()
    assert rc == 0  # cron mode: findings != failure


def test_cli_cron_exit_two_on_real_error(kb_tmp: Path, capsys):
    """--cron: echter Runner-Error (fehlende memory-dir) → Exit 2."""
    rc = kck.main(
        ["--kb-root", str(kb_tmp), "--memory-dir", str(kb_tmp / "ghost"), "--cron"]
    )
    capsys.readouterr()
    assert rc == 2


# ---------------- Backwards-Compat: echtes ~/kb/ ----------------

def test_real_kb_runs_without_exception():
    """Read-only Lauf gegen echtes ~/kb/. Darf findings haben, aber keine
    Runner-Exceptions."""
    kb = Path.home() / "kb"
    if not kb.exists():
        pytest.skip("kein ~/kb auf dieser Maschine")
    report = kck.run_currency(kb)
    assert not any("exception" in e.lower() for e in report.errors), report.errors
