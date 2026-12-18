"""Voce 76: celle di circa 2 x 2 km costruite da OpenStreetMap (drivenow/cells.py). Overpass e rete sono sempre finti."""
import math

import pytest

from drivenow import cells
from drivenow.cells import codice_cella, riquadro, riquadro_dati

CODICI = {
    "Amburgo": (53.5503, 9.9930, "7975_6269", (53.55, 9.969507, 53.568, 9.99981)),
    "Torino": (45.0703, 7.6869, "7503_7364", (45.054, 7.664176, 45.072, 7.68966)),
    "Brescia": (45.5416, 10.2118, "7530_7400", (45.54, 10.2022, 45.558, 10.227903)),
    "Helsinki": (60.1699, 24.9384, "8342_5664", None),
    "Monaco": (48.1372, 11.5756, "7674_7102", None),
    "Amsterdam": (52.3676, 4.9041, "7909_6271", None),
}


def test_codice_cella_valori_fissati_e_bordi():
    for nome, (lat, lon, codice, box) in CODICI.items():
        assert codice_cella(lat, lon) == codice, nome
        assert codice_cella(lat, lon) == codice_cella(lat, lon)
        if box is not None:
            assert riquadro(codice) == pytest.approx(box, abs=1e-6), nome
    # poli e antimeridiano
    assert codice_cella(90, 180) == "9999_3"
    assert codice_cella(-90, -180) == "0_0"
    # bordo sud-ovest nella cella, nord-est nella vicina
    for codice in ("7975_6269", "7503_7364", "7530_7400"):
        s, o, n, e = riquadro(codice)
        assert codice_cella(s, o) == codice
        j, i = (int(x) for x in codice.split("_"))
        assert codice_cella(n, o) == f"{j + 1}_{codice_cella(n, o).split('_')[1]}"
        assert codice_cella(n - 1e-6, e - 1e-6) == codice
        assert codice_cella(s, e) != codice
        assert codice_cella(n, o) != codice
    for male in ("", "abc", "7975", "7975_", "_6269", "7975_6269_1", "-1_5", "12345_1", "1_1234567890",
                 "10000_0", "0_99999", "7975_999999"):
        with pytest.raises(ValueError):
            riquadro(male)


def test_cella_di_circa_2_km_a_ogni_latitudine():
    for lat in (0.0, 30.0, 45.0, 53.0, 60.0, 66.0):
        codice = codice_cella(lat + 0.0005, 10.0)
        s, o, n, e = riquadro(codice)
        centro = (s + n) / 2
        ew = (e - o) * 111320.0 * math.cos(math.radians(centro))
        ns = (n - s) * 111320.0
        assert 1900 <= ew <= 2100, (lat, ew)
        assert 1900 <= ns <= 2100, (lat, ns)


def test_riquadro_dati_allargato_di_300_m():
    s, o, n, e = riquadro("7975_6269")
    ds, do, dn, de = riquadro_dati("7975_6269")
    centro = (s + n) / 2
    assert s - ds == pytest.approx(300 / 111320, rel=1e-6)
    assert dn - n == pytest.approx(300 / 111320, rel=1e-6)
    assert o - do == pytest.approx(300 / (111320 * math.cos(math.radians(centro))), rel=1e-6)
    assert de - e == pytest.approx(o - do, rel=1e-6)
    assert cells.MARGINE_M == 300.0 and cells.LAT_PASSO_U == 18_000
    ds, do, dn, de = riquadro_dati("7975_6269", 100.0)
    assert s - ds == pytest.approx(100 / 111320, rel=1e-6)


def test_celle_intorno_il_proprio_codice_per_primo_senza_doppioni():
    lat, lon = CODICI["Amburgo"][:2]
    c = cells.celle_intorno(lat, lon, 200.0)
    assert c[0] == "7975_6269" and len(set(c)) == len(c)
    assert cells.celle_intorno(lat, lon, 1.0)[0] == "7975_6269"
    # a ridosso del bordo nord-est compaiono le vicine
    s, o, n, e = riquadro("7975_6269")
    vicino = cells.celle_intorno(n - 0.0001, e - 0.0001, 200.0)
    assert vicino[0] == "7975_6269" and "7975_6270" in vicino and any(c.startswith("7976_") for c in vicino)
