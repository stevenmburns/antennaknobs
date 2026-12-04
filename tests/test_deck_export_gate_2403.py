"""AK#2403 stage 3: a network deck's download takes the solve gate.

Writing a network into an export deck measures the antenna with one momwire
bs2 solve (`nec5_station.station_deck`, the pinned knots and the writer's
self-check). On the hosted server every solve is admitted by the cost model,
runs on the session's lane, and, for an opened deck or a block program, holds
the deck slot under its solve budget; the measuring solve does too
(`server._gated_deck_write`). Over the hosted size cap the download is a 413
naming why, and nothing is solved. A writer called on the hosted server
without the gate's token refuses by name before any solve (`require_gate`),
so no caller can solve inline by going around the endpoint.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

# The server first: it registers the examples, and importing the adapter
# ahead of it is a circular import.
import antennaknobs.web.server as _server
import antennaknobs.nec5_station as station
import antennaknobs.web.adapter as _adapter
import antennaknobs.web.cost as _cost
from antennaknobs.web.examples import example_for

# A small catalog design whose network is on the reduction route (a stub).
NETWORK = "verticals.stub_matched_vertical"
PLAIN = "dipoles.invvee"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(_server.app)


@pytest.fixture
def solves(monkeypatch):
    """Every measuring solve the writers start, with the token it carried."""
    seen = []
    real = station._measuring_engine

    def spy(builder, ground, cancel, require_gate):
        engine = real(builder, ground, cancel, require_gate)  # refuses first
        seen.append(cancel)
        return engine

    monkeypatch.setattr(station, "_measuring_engine", spy)
    return seen


def _post(client, geometry, dialect="nec2"):
    return client.post("/export_nec", json={"geometry": geometry, "dialect": dialect})


@pytest.mark.parametrize("dialect", ["nec2", "nec4", "nec5"])
def test_a_hosted_download_over_the_size_cap_is_refused_and_never_solved(
    client, monkeypatch, solves, dialect
):
    monkeypatch.setattr(_server, "_HOSTED", True)
    monkeypatch.setattr(_adapter, "_HOSTED", True)
    monkeypatch.setattr(_cost, "MAX_BASIS", 5)
    r = _post(client, NETWORK, dialect)
    assert r.status_code == 413, r.text
    detail = r.json()["detail"]
    assert detail.startswith(_server.DECK_SOLVE_REFUSAL), detail
    assert "over the live momwire limit of 5" in detail, detail
    assert solves == []


def test_a_hosted_download_under_the_cap_solves_under_the_turns_token(
    client, monkeypatch, solves
):
    monkeypatch.setattr(_server, "_HOSTED", True)
    monkeypatch.setattr(_adapter, "_HOSTED", True)
    r = _post(client, NETWORK)
    assert r.status_code == 200, r.text
    assert "\nTL " in r.text or "\nNT " in r.text
    assert len(solves) == 1 and solves[0] is not None


def test_a_hosted_writer_called_without_the_gate_refuses_before_solving(
    monkeypatch, solves
):
    """What a caller that goes around `_gated_deck_write` meets (the Files
    tab's Source for an .ez calls the writer itself)."""
    monkeypatch.setattr(_adapter, "_HOSTED", True)
    ex = example_for(NETWORK)
    with pytest.raises(NotImplementedError) as exc:
        ex.nec_export({"geometry": NETWORK})
    assert station.UNGATED_SOLVE_REFUSAL in str(exc.value)
    assert "NEC-2 deck" in str(exc.value)
    assert solves == []


def test_a_design_with_no_network_solve_takes_no_gate(client, monkeypatch, solves):
    """A plain design's deck runs no solve, so the size cap never refuses
    it: the download is what it always was."""
    monkeypatch.setattr(_server, "_HOSTED", True)
    monkeypatch.setattr(_adapter, "_HOSTED", True)
    monkeypatch.setattr(_cost, "MAX_BASIS", 5)
    r = _post(client, PLAIN)
    assert r.status_code == 200, r.text
    assert solves == []


def test_a_local_download_solves_through_the_lane_too(client, solves):
    r = _post(client, NETWORK, "nec5")
    assert r.status_code == 200, r.text
    assert len(solves) == 1 and solves[0] is not None
