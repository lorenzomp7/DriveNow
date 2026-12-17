"""Voce 85: verifica dell'ID token Firebase con la sola libreria standard (drivenow/firebase_token.py), senza rete."""
import hashlib
import json

import pytest

import jwt_finto as J
from drivenow.firebase_token import (ChiaviNonDisponibili, TokenNonValido, VerificaFirebase, pkcs1_verifica)

ORA = 1_800_000_000.0


def verificatore(**kw):
    chiamate = []

    def scarica():
        chiamate.append(1)
        return json.dumps({"keys": [J.jwk("k1")]}).encode(), kw.pop("max_age", 3600)

    t = [ORA]
    v = VerificaFirebase(J.PROGETTO, scarica=scarica, now=lambda: t[0])
    return v, chiamate, t


def test_token_buono_da_il_sub():
    v, _, _ = verificatore()
    assert v.verifica(J.token(ORA, sub="abc")) == "abc"


def test_vettore_noto_pkcs1():
    n, e, d = J.coppia()
    msg = b"intestazione.corpo"
    firma = J.firma_pkcs1(msg, n, d)
    assert pkcs1_verifica(n, e, firma, msg)
    assert not pkcs1_verifica(n, e, firma, msg + b"x")
    assert not pkcs1_verifica(n, e, firma[:-1], msg)                  # lunghezza diversa dal modulo
    assert not pkcs1_verifica(n, e, b"\x00" + firma, msg)
    k = len(firma)
    for em in (b"\x00\x02" + b"\xff" * (k - 52) + b"\x00" + J.PREFISSO_SHA256 + hashlib.sha256(msg).digest(),   # tipo 2
               b"\x00\x01" + b"\xff" * (k - 52) + b"\x01" + J.PREFISSO_SHA256 + hashlib.sha256(msg).digest(),   # niente 00
               b"\x00\x01" + b"\xff" * (k - 55) + b"\x00" + J.PREFISSO_SHA256[:-1] + b"\x00" + hashlib.sha256(msg).digest(),
               b"\x00\x01" + b"\xff" * 8 + b"\x00" + J.PREFISSO_SHA256 + hashlib.sha256(msg).digest()
               + b"\x00" * (k - 11 - 51)):                            # riempimento corto, coda dopo il digest
        s = pow(int.from_bytes(em.ljust(k, b"\x00")[:k], "big"), d, n).to_bytes(k, "big")
        assert not pkcs1_verifica(n, e, s, msg)
    # un riempimento di 0xFF troppo corto (meno di 8 byte) e' rifiutato anche se il resto e' esatto
    t = J.PREFISSO_SHA256 + hashlib.sha256(msg).digest()
    corto = b"\x00\x01" + b"\xff" * 7 + b"\x00" + t
    corto = b"\x00" * (k - len(corto)) + corto
    assert not pkcs1_verifica(n, e, pow(int.from_bytes(corto, "big"), d, n).to_bytes(k, "big"), msg)


@pytest.mark.parametrize("modifica", [
    lambda t: t[:-4] + ("AAAA" if not t.endswith("AAAA") else "BBBB"),          # firma alterata
    lambda t: t.rsplit(".", 1)[0] + ".",                                         # senza firma
    lambda t: "x" + t,
    lambda t: t + "." + t,
])
def test_firma_o_forma_sbagliate_rifiutate(modifica):
    v, _, _ = verificatore()
    with pytest.raises(TokenNonValido):
        v.verifica(modifica(J.token(ORA)))


def test_alg_none_hs256_kid_sconosciuto_e_campi_sbagliati():
    v, _, _ = verificatore()
    casi = [J.token(ORA, alg="none"), J.token(ORA, alg="HS256"), J.token(ORA, kid="sconosciuto"),
            J.token(ORA, exp=int(ORA) - 1), J.token(ORA, exp=int(ORA)), J.token(ORA, iat=int(ORA) + 61),
            J.token(ORA, auth_time=int(ORA) + 61), J.token(ORA, auth_time=None), J.token(ORA, exp="9" * 3),
            J.token(ORA, progetto=J.ALTRO_PROGETTO), J.token(ORA, aud=J.ALTRO_PROGETTO),
            J.token(ORA, iss="https://securetoken.google.com/" + J.ALTRO_PROGETTO),
            J.token(ORA, iss="https://accounts.google.com"), J.token(ORA, sub=""), J.token(ORA, sub=None),
            J.token(ORA, sub="x" * 129), J.token(ORA, sub=5), J.token(ORA, seme="altra"), "a.b.c", "", "solo",
            J.token(ORA, extra="x" * 5000)]
    for tok in casi:
        with pytest.raises(TokenNonValido):
            v.verifica(tok)
    assert v.verifica(J.token(ORA, iat=int(ORA) + 59, auth_time=int(ORA) + 59, exp=int(ORA) + 1))


def test_scaduto_con_il_passare_del_tempo():
    v, _, t = verificatore()
    tok = J.token(ORA)
    assert v.verifica(tok)
    t[0] = ORA + 3600
    with pytest.raises(TokenNonValido):
        v.verifica(tok)


def test_cache_un_solo_scaricamento_finche_vale_max_age():
    v, chiamate, t = verificatore(max_age=300)
    for _ in range(5):
        v.verifica(J.token(ORA))
    assert len(chiamate) == 1
    t[0] = ORA + 301
    v.verifica(J.token(t[0]))
    assert len(chiamate) == 2


def test_kid_nuovo_scarica_al_massimo_ogni_60_s():
    v, chiamate, t = verificatore()
    with pytest.raises(TokenNonValido):
        v.verifica(J.token(ORA, kid="nuovo"))
    assert len(chiamate) == 1                       # il primo scaricamento (cache vuota)
    for _ in range(3):
        with pytest.raises(TokenNonValido):
            v.verifica(J.token(ORA, kid="nuovo"))
    assert len(chiamate) == 1                       # entro 60 s: nessun altro
    t[0] += 61
    with pytest.raises(TokenNonValido):
        v.verifica(J.token(t[0], kid="nuovo"))
    assert len(chiamate) == 2


def test_scaricamento_fallito_con_cache_vuota_non_disponibile():
    def rotto():
        raise OSError("rete")
    v = VerificaFirebase(J.PROGETTO, scarica=rotto, now=lambda: ORA)
    with pytest.raises(ChiaviNonDisponibili):
        v.verifica(J.token(ORA))
    # un corpo che non e' un JWK Set: stessa cosa, mai un token accettato
    v = VerificaFirebase(J.PROGETTO, scarica=lambda: (b"{}", 60), now=lambda: ORA)
    with pytest.raises(ChiaviNonDisponibili):
        v.verifica(J.token(ORA))


def test_senza_progetto_non_si_crea():
    with pytest.raises(ValueError):
        VerificaFirebase("", scarica=lambda: (b"", 1))


def test_accesso_anonimo_o_claim_firebase_mancante_rifiutati():
    v, _, _ = verificatore()
    for firebase in ({"sign_in_provider": "anonymous"}, {"sign_in_provider": "anonymous", "identities": {}}, "anonymous",
                     {}, {"sign_in_provider": ""}, {"sign_in_provider": 5}, None):
        with pytest.raises(TokenNonValido):
            v.verifica(J.token(ORA, firebase=firebase))
    assert v.verifica(J.token(ORA, firebase={"sign_in_provider": "password"}))
