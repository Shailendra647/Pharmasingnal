"""The change report's classification logic, without a database.

The repository queries are exercised by tests/integration/test_changes_page.py;
here the stored rows are supplied directly so every branch of the comparison
can be pinned: appeared, dropped out, a verdict that moved as history grew,
and the dossier fingerprint flags.
"""
from __future__ import annotations

import pytest

from app.services import changes_service as svc

QUARTERS = ["2099Q1", "2099Q2", "2099Q3"]


class _Closing:
    def close(self) -> None:
        pass


def _history(a_by_quarter: dict[str, int], *, event_cases: int = 50) -> dict:
    return {
        quarter: {
            "quarter": quarter, "a": a, "drug_cases": 100,
            "event_cases": event_cases, "population_cases": 1000,
        }
        for quarter, a in a_by_quarter.items()
    }


@pytest.fixture()
def report(monkeypatch):
    candidates = [
        {"signal_id": 1, "drug": "DRUGA", "event": "EVANTA", "prr": 5.0,
         "prr_screen": True, "a_previous": 0, "a_latest": 12},
        {"signal_id": 2, "drug": "DRUGB", "event": "EVENTB", "prr": 4.0,
         "prr_screen": True, "a_previous": 12, "a_latest": 0},
        {"signal_id": 3, "drug": "DRUGC", "event": "EVENTC", "prr": 3.1,
         "prr_screen": True, "a_previous": 10, "a_latest": 10},
    ]
    histories = {
        # appears: nothing in Q2/Q3, elevated in Q4
        ("DRUGA", "EVANTA"): _history({"2099Q1": 0, "2099Q2": 0, "2099Q3": 12}),
        # drops out: elevated in Q2, gone in Q3
        ("DRUGB", "EVENTB"): _history({"2099Q1": 5, "2099Q2": 12, "2099Q3": 0}),
        # present in every quarter: insufficient until two baselines exist
        ("DRUGC", "EVENTC"): _history(
            {"2099Q1": 10, "2099Q2": 10, "2099Q3": 10}, event_cases=40),
    }
    dossier_rows = [{
        "drug": "DRUGA", "event": "EVANTA", "mode": "all",
        "investigation_type": "comprehensive", "id": 9, "status": "VERIFIED",
        "computed_at": None, "copies": 2,
        "latest_corpus_revision": "corpus-2",
        "previous_corpus_revision": "corpus-1",
        "latest_figures": "figures-1", "previous_figures": "figures-1",
        "previous_id": 8, "previous_computed_at": None,
    }]

    monkeypatch.setattr(svc.repo, "connect", lambda url: _Closing())
    monkeypatch.setattr(svc.repo, "loaded_quarters", lambda conn: QUARTERS)
    monkeypatch.setattr(svc.repo, "latest_refresh", lambda conn: None)
    monkeypatch.setattr(svc.repo, "candidate_pairs",
                        lambda conn, **kwargs: candidates)
    monkeypatch.setattr(svc.repo, "pair_histories",
                        lambda conn, pairs, quarters: histories)
    monkeypatch.setattr(svc.repo, "dossier_changes",
                        lambda conn, limit: dossier_rows)
    return svc.ChangesService("postgresql://unused").refresh_report()


def test_compares_the_two_latest_loaded_quarters(report):
    assert report["available"] is True
    assert report["quarters"]["previous"] == "2099Q2"
    assert report["quarters"]["latest"] == "2099Q3"
    assert report["candidates"] == 3


def test_appeared_and_dropped_out_are_classified_by_the_screen(report):
    changes = {(row["drug"], row["event"]): row
               for row in report["screening_changes"]}
    assert changes[("DRUGA", "EVANTA")]["change"] == "appeared"
    assert changes[("DRUGB", "EVENTB")]["change"] == "dropped_out"
    # DRUGC cleared the bar in both quarters, so it is not a screening change.
    assert ("DRUGC", "EVENTC") not in changes
    assert report["appeared_total"] == 1
    assert report["dropped_total"] == 1


def test_a_pair_that_gets_enough_history_moves_verdict(report):
    moves = {(row["drug"], row["event"]): row for row in report["verdict_moves"]}
    move = moves[("DRUGC", "EVENTC")]
    assert move["previous"]["verdict"] == "insufficient"
    assert move["latest"]["verdict"] == "consistent"
    assert move["latest"]["modifier"] == "consistent"
    assert move["quarters_evaluable"] == 3


def test_dossier_flags_follow_the_two_fingerprints(report):
    row = report["dossier_changes"][0]
    assert row["label_changed"] is True
    assert row["figures_changed"] is False
    assert report["dossier_truncated"] is False


def test_one_loaded_quarter_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(svc.repo, "connect", lambda url: _Closing())
    monkeypatch.setattr(svc.repo, "loaded_quarters", lambda conn: ["2099Q1"])
    monkeypatch.setattr(svc.repo, "latest_refresh", lambda conn: None)
    monkeypatch.setattr(svc.repo, "dossier_changes", lambda conn, limit: [])
    report = svc.ChangesService("postgresql://unused").refresh_report()
    assert report["available"] is False
    assert "only one quarter" in report["reason"].lower()
