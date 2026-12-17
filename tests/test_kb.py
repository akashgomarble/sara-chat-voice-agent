from datetime import date
from pathlib import Path

import pytest
import yaml

from sara.kb import KnowledgeBase

ROOT = Path(__file__).resolve().parent.parent


def test_all_served_facts_have_source_and_as_of(kb):
    for f in kb.served():
        assert f.source.startswith("http"), f.id
        assert f.as_of, f.id


def test_unverified_status_never_served(tmp_path):
    p = tmp_path / "k.yaml"
    p.write_text(yaml.safe_dump({"version": "t", "facts": [
        {"id": "a", "topic": "A", "text": "ok 5%", "as_of": "2026-01-01", "source": "https://x", "status": "official"},
        {"id": "b", "topic": "B", "text": "shaky 9%", "as_of": "2026-01-01", "source": "https://x", "status": "unverified"}]}))
    kb = KnowledgeBase.load(p)
    assert [f.id for f in kb.served()] == ["a"]
    assert "shaky" not in kb.prompt_block(date(2026, 12, 14))
    assert 9 not in {int(x) for x in kb.allowed(date(2026, 12, 14))["percent"]}


def test_duplicate_ids_rejected(tmp_path):
    p = tmp_path / "k.yaml"
    f = {"id": "a", "topic": "A", "text": "t", "as_of": "2026-01-01", "source": "https://x", "status": "official"}
    p.write_text(yaml.safe_dump({"facts": [f, dict(f)]}))
    with pytest.raises(ValueError):
        KnowledgeBase.load(p)


def test_review_dates_not_expired_today(kb):
    """Fails the day a volatile fact passes its review_by: a prompt to re-verify, not a bug."""
    overdue = kb.overdue(date.today())
    assert not overdue, f"re-verify these facts: {[f.id for f in overdue]}"


def test_repo_rate_fact_is_current(kb):
    f = {x.id: x for x in kb.served()}["rbi.repo_rate"]
    assert "6.00%" in f.text and f.volatility == "high" and f.review_by


def test_prompt_lists_unverified_topics_for_honesty(kb):
    block = kb.prompt_block(date(2026, 12, 14))
    assert "NO VERIFIED FIGURE" in block and "item-level GST rate" in block


def test_no_item_level_rates_in_kb(kb):
    # deliberate: item-level GST rates are too many and too volatile; Sara points to the rate finder
    assert not any("HSN 6" in f.text or "slippers" in f.text.lower() for f in kb.served())


def test_kb_fits_in_cached_prefix(kb):
    assert len(kb.prompt_block(date(2026, 12, 14))) < 14000     # ~3.5k tokens


def test_doctor_lists_unreviewed_facts(kb):
    assert len(kb.needs_human_check()) == len(kb.served())     # nobody has verified yet: be honest about it
