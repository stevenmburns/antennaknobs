"""Export an antennaknobs builder to a NEC-5 card deck (``.nec``).

The NEC-2 twin of this is `nec_export.export_nec`. Both exist for the same
reason — a user wants the file, whatever engines are on their machine — and
neither needs an engine binary to write one: `NEC5Engine(require_exe=False)` is
the deck-writer mode issue #1376 added for the catalog export.

**One writer, two callers.** `scripts/nec5_corpus/export_catalog_nec5.py` wrote
the header and stripped the engine's own ``CM`` line itself, and the app's
Download button (#1389) needs the same bytes — so the header lives here and both
call it. A second copy is how the download and the corpus tool's
``catalog-nec5/`` would come to disagree about the same design, and the
disagreement would look like a bug in one of the engines rather than in a
comment.

What this refuses, and it is a different list from the NEC-2 writer's:

* **TL / virtual-driver networks** — refused by default. NEC-5 has no native
  card for most of them; the app solves them by a multiport-Y reduction
  outside the field solve, one deck per driven port, so there is no faithful
  deck at EVERY frequency. (The catalog export writes the per-port decks
  instead, which is a set of files rather than a download.)
  ``networks=True`` writes one anyway, at ONE frequency:
  `nec5_station.station_deck` (AK#2209), each line as a ``TL`` and each
  two-port as an ``NT`` of its Y at that frequency, virtual nodes as pinned
  phantom knots, and a network some part of which has no card of its own
  (an autotransformer, a floating balun or gap, a balanced line) reduced onto
  its terminals as ``NT`` cards. ``antennaknobs export --dialect nec5`` and
  the app's Download ask for it (AK#2403: an export carries the whole
  problem at its one frequency); the catalog corpus keeps the refusal and
  writes its per-port decks, since its files hold at every frequency. What
  the station writer cannot spell is refused by name (`StationDeckRefusal`),
  never by this sentence.
* **Buried, ground-contact and graded designs** — served here and refused by
  the NEC-2 writer. That asymmetry is the whole point of #1389: the user who
  most needs a deck for `verticals.buried_radial_vertical` was being handed
  PyNEC's refusal for a deck they never asked for.
"""

from __future__ import annotations

from .card_text import card_text
from .engines.nec5 import NEC5Engine, _network_needs_reducer

# The engine stamps its own comment line; the exported deck carries a header
# that says which design, mesh and ground it is instead.
_ENGINE_CM = "CM antennaknobs NEC5Engine deck\n"

_LICENCE_CM = "MIT licence, github.com/stevenmburns/antennaknobs"


def catalog_header(design: str, rung: str, ground_name: str, freq_mhz, note: str = ""):
    """The two (or three) ``CM`` lines every exported NEC-5 deck opens with.

    Byte-for-byte the header `export_catalog_nec5.py` has written since #1376,
    because the app's download of a design at a catalog rung and ground must be
    the same file the corpus tool's zip ships for it — that equality is the gate
    on #1389, and it only holds if there is one spelling of this text.
    """
    header = card_text(
        f"CM antennaknobs catalog design {design} ({rung} mesh, {ground_name} ground)\n"
        f"CM {freq_mhz} MHz; {_LICENCE_CM}\n"
    )
    if note:
        header += f"CM {card_text(note)}\n"
    return header


def export_nec5(
    builder,
    *,
    ground=None,
    freq=None,
    design: str,
    rung: str,
    ground_name: str,
    header_freq=None,
    note: str = "",
    sources=None,
    wire_radius=None,
    networks: bool = False,
    cancel=None,
    require_gate: bool = False,
) -> str:
    """Return a NEC-5 card deck (str) for ``builder``.

    ground       : NEC5Engine's spec — None/"free", "pec",
                   ("finite", eps_r, sigma).
    freq         : solve frequency in MHz for the FR card; defaults to
                   ``builder.freq``.
    design       : dotted design name for the header.
    rung / ground_name : the header's words for this mesh and ground.
    header_freq  : the frequency the HEADER names, when it differs from the
                   card's — the catalog export names the design's own frequency
                   while writing a rung-scaled builder. Defaults to ``freq``.
    sources      : passed through to `NEC5Engine.deck` for a per-port deck.
    wire_radius  : the web slot's radius field (QRZ #170), NEC5Engine's
                   ``wire_radius``: 0.0005 or None is "auto" (the design's own).
    networks     : write a network that needs the reduction as ONE station
                   deck at ``freq`` (`nec5_station.station_deck`) instead of
                   refusing it; what that writer cannot spell still refuses,
                   naming the element and why.
    cancel, require_gate: the station writer's (`station_deck`): the
                   measuring solve's CancelToken, and whether a solve without
                   one is refused (the hosted server's gate).

    The deck keeps the design's dimensions, and a NEC engine reads its ``FR``
    with c = 299.8 m·MHz where antennaknobs solves at the SI 299.792458
    (`builder.C_LIGHT_MHZ_M`). So a NEC solve of the deck models an antenna
    2.5e-5 shorter electrically than the design, which moves Z by about 2e-4
    (AK#2359, kept on purpose: the deck states the design's numbers). A ``TL``
    card is the exception: its length is written for NEC's c, so a line keeps
    the design's phase. Solved at the design's c, the deck gives the design's
    Z to card precision (`tests/test_export_gives_the_designs_answer_2360.py`).
    """
    freq = float(builder.freq if freq is None else freq)
    eng = NEC5Engine(builder, ground=ground, require_exe=False, wire_radius=wire_radius)
    if sources is None and _network_needs_reducer(builder.build_network()):
        if networks:
            return _station_export(
                builder,
                ground=ground,
                freq=freq,
                design=design,
                rung=rung,
                ground_name=ground_name,
                header_freq=header_freq,
                note=note,
                wire_radius=wire_radius,
                cancel=cancel,
                require_gate=require_gate,
            )
        raise NotImplementedError(
            "NEC-5 export of TL/virtual-driver networks (and distributed "
            "finite-gap ports) is not supported: the app solves those by a "
            "multiport-Y reduction over one deck per driven port, not by native "
            "NEC-5 cards, so there is no faithful single-deck representation."
        )
    deck = eng.deck([freq], sources=sources)
    header = catalog_header(
        design,
        rung,
        ground_name,
        freq if header_freq is None else header_freq,
        note=note,
    )
    return header + deck.replace(_ENGINE_CM, "", 1)


def _station_export(
    builder,
    *,
    ground,
    freq,
    design,
    rung,
    ground_name,
    header_freq,
    note,
    wire_radius,
    cancel=None,
    require_gate=False,
) -> str:
    """`export_nec5`'s deck for a network on the reduction route: the station
    deck at ``freq``, under the same catalog header. A refusal names the
    design, the element and why NEC-5 cannot carry it."""
    from .nec5_station import (  # noqa: PLC0415 — the station writer, on use
        StationDeckRefusal,
        station_deck,
    )

    try:
        sd = station_deck(
            builder,
            freq=freq,
            ground=ground,
            title=design,
            wire_radius=wire_radius,
            cancel=cancel,
            require_gate=require_gate,
        )
    except StationDeckRefusal as exc:
        raise NotImplementedError(
            f"a NEC-5 deck of {design} cannot carry its network: {exc}"
        ) from None
    header = catalog_header(
        design,
        rung,
        ground_name,
        freq if header_freq is None else header_freq,
        note=note,
    )
    return header + sd.text
