"""Voce 81: fonti di traffico gratuite e senza chiave scelte per zona (drivenow/sources/__init__.py, drivenow/fonti.py).

Nessuna rete vera: le fonti sono sempre finte."""
import importlib

import pytest

from drivenow.cells import codice_cella, riquadro_dati
from drivenow.sources import REGISTRO, Fonte, fonti_per_riquadro

PUNTI = {
    "Torino": (45.0703, 7.6869),
    "Brescia": (45.5416, 10.2118),
    "Amburgo": (53.5503, 9.9930),
    "Monaco": (48.1372, 11.5756),
    "Helsinki": (60.1699, 24.9384),
    "Amsterdam": (52.3676, 4.9041),
}


def _nomi(citta):
    return [f.nome for f in fonti_per_riquadro(riquadro_dati(codice_cella(*PUNTI[citta])))]


def test_registro_campi_completi():
    assert REGISTRO and len({f.nome for f in REGISTRO}) == len(REGISTRO)
    for f in REGISTRO:
        assert isinstance(f, Fonte)
        importlib.import_module("drivenow.sources." + f.modulo)
        s, o, n, e = f.riquadro
        assert -90 <= s < n <= 90 and -180 <= o < e <= 180, f.nome
        assert f.licenza.strip() and f.attribuzione.strip(), f.nome
        assert f.ritmo >= 60, f.nome


def test_here_escluso_dall_elenco_automatico():
    tutto = fonti_per_riquadro((-90.0, -180.0, 90.0, 180.0))
    assert "here" not in [f.nome for f in tutto]
    assert any(f.nome == "here" and not f.automatica for f in REGISTRO)
    for chiave in ("here", "tomtom", "waze", "mobilithek"):
        assert not any(chiave in f.nome or chiave in f.modulo for f in REGISTRO if f.automatica), chiave


def test_cella_di_torino_usa_solo_torino():
    assert _nomi("Torino") == ["torino"]


def test_copertura_amburgo_monaco_helsinki_amsterdam():
    assert _nomi("Amburgo") == ["autobahn", "hamburg-polizei", "hamburg-baustellen", "hamburg-verkehrslage"]
    assert _nomi("Monaco") == ["autobahn"]
    assert _nomi("Helsinki") == ["digitraffic"]
    assert _nomi("Amsterdam") == ["ndw"]
    assert _nomi("Brescia") == []
