"""Verification of a Firebase ID token (RS256 JWT) with the standard library only (voce 85).

The server checks the token and never keeps it: ``VerificaFirebase.verifica`` returns the ``sub`` of the token (used for an
instant by the rate limit in memory, never written anywhere) or raises.

- Signature: RSA PKCS#1 v1.5 with SHA-256, ``pow(signature, e, n)``. The result is compared in constant time with the
  *whole* expected encoding (``00 01 FF..FF 00`` + DigestInfo + hash, as long as the modulus): never a partial comparison,
  never a parser of the padding. The signature must be exactly as long as the modulus.
- Header: ``alg`` must be ``RS256`` and the ``kid`` must be one of Google's public keys. Payload: ``iss`` is
  ``https://securetoken.google.com/<project>``, ``aud`` is the project, ``exp`` in the future, ``iat`` and ``auth_time`` not
  later than now + 60 s, ``sub`` a non-empty string of at most 128 characters. A token above 4096 bytes is refused.
- The project id comes from the caller (the server reads ``DRIVENOW_FIREBASE_PROJECT``): no value of any project is in the code.
- Google's public keys: the JWK set of the Firebase ID tokens (``CHIAVI_URL``), downloaded with ``urllib`` (timeout 5 s) outside
  any lock, kept until the ``max-age`` of ``Cache-Control``. An unknown ``kid`` triggers at most one new download every 60 s.
  Keys that cannot be downloaded (and none in the cache) mean ``ChiaviNonDisponibili``: the server answers 503, never accepts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time
import urllib.request
from typing import Callable, Dict, Optional, Tuple

CHIAVI_URL = "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
TOKEN_MAX = 4096
TOLLERANZA_S = 60.0
RISCARICA_MIN_S = 60.0
MAX_AGE_MAX_S = 86400
MAX_AGE_DEFAULT_S = 3600
MODULO_MIN_BIT = 1024
SUB_MAX = 128
PREFISSO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")     # DER of DigestInfo for SHA-256 (without the hash)


class TokenNonValido(Exception):
    pass


class ChiaviNonDisponibili(Exception):
    pass


def _b64(s: str) -> bytes:
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise ValueError("base64url")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def pkcs1_verifica(n: int, e: int, firma: bytes, messaggio: bytes) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256, by comparing the whole encoded message."""
    k = (n.bit_length() + 7) // 8
    t = PREFISSO_SHA256 + hashlib.sha256(messaggio).digest()
    if n.bit_length() < MODULO_MIN_BIT or e < 3 or e % 2 == 0 or len(firma) != k or k < len(t) + 11:
        return False
    s = int.from_bytes(firma, "big")
    if s >= n:
        return False
    atteso = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(pow(s, e, n).to_bytes(k, "big"), atteso)


def _max_age(cache_control: str) -> int:
    m = re.search(r"max-age=(\d+)", cache_control or "")
    return min(int(m.group(1)), MAX_AGE_MAX_S) if m else MAX_AGE_DEFAULT_S


def scarica_chiavi() -> Tuple[bytes, int]:
    """(body of the JWK set, seconds it may be kept) from Google, timeout 5 s."""
    richiesta = urllib.request.Request(CHIAVI_URL, headers={"User-Agent": "drivenow"})
    with urllib.request.urlopen(richiesta, timeout=5) as r:
        return r.read(262144), _max_age(r.headers.get("Cache-Control", ""))


def _leggi_chiavi(corpo: bytes) -> Dict[str, Tuple[int, int]]:
    try:
        keys = json.loads(corpo)["keys"]
    except (ValueError, TypeError, KeyError):
        return {}
    out: Dict[str, Tuple[int, int]] = {}
    for k in keys if isinstance(keys, list) else []:
        try:
            if k["kty"] != "RSA" or k.get("alg", "RS256") != "RS256" or not isinstance(k["kid"], str):
                continue
            out[k["kid"]] = (int.from_bytes(_b64(k["n"]), "big"), int.from_bytes(_b64(k["e"]), "big"))
        except (KeyError, TypeError, ValueError):
            continue
    return out


class VerificaFirebase:
    def __init__(self, progetto: str, scarica: Callable[[], Tuple[bytes, int]] = scarica_chiavi,
                 now: Callable[[], float] = time.time) -> None:
        if not isinstance(progetto, str) or not progetto.strip():
            raise ValueError("serve l'id del progetto")
        self.progetto = progetto.strip()
        self._scarica, self._now = scarica, now
        self._lock = threading.Lock()
        self._chiavi: Dict[str, Tuple[int, int]] = {}
        self._scade = 0.0
        self._ultimo_scarico = -1e18
        self._fallito = -1e18

    def _chiavi_per(self, kid: str) -> Optional[Tuple[int, int]]:
        ora = self._now()
        with self._lock:
            ok = ora < self._scade and bool(self._chiavi)
            if ok and kid in self._chiavi:
                return self._chiavi[kid]
            if ok and ora - self._ultimo_scarico < RISCARICA_MIN_S:
                return None                       # unknown kid: not again before 60 s
            if not ok and ora - self._fallito < RISCARICA_MIN_S:
                raise ChiaviNonDisponibili()      # the last download failed less than 60 s ago: do not hammer Google
            self._ultimo_scarico = ora
        try:                                      # the network outside the lock
            corpo, max_age = self._scarica()
            chiavi = _leggi_chiavi(corpo)
        except Exception:                         # any failure of the download: no keys
            chiavi = {}
            max_age = 0
        if not chiavi:
            with self._lock:
                self._chiavi, self._scade, self._fallito = {}, 0.0, ora
            raise ChiaviNonDisponibili()
        with self._lock:
            self._chiavi, self._scade = chiavi, ora + max_age
        return chiavi.get(kid)

    def verifica(self, token: str) -> str:
        """The ``sub`` of a valid token; ``TokenNonValido`` or ``ChiaviNonDisponibili`` otherwise."""
        if not isinstance(token, str) or not token or len(token) > TOKEN_MAX:
            raise TokenNonValido()
        parti = token.split(".")
        if len(parti) != 3:
            raise TokenNonValido()
        try:
            testa, corpo, firma = json.loads(_b64(parti[0])), json.loads(_b64(parti[1])), _b64(parti[2])
        except (ValueError, TypeError):
            raise TokenNonValido()
        if not isinstance(testa, dict) or not isinstance(corpo, dict) or testa.get("alg") != "RS256":
            raise TokenNonValido()
        kid = testa.get("kid")
        if not isinstance(kid, str) or not kid:
            raise TokenNonValido()
        chiave = self._chiavi_per(kid)
        if chiave is None or not pkcs1_verifica(chiave[0], chiave[1], firma, (parti[0] + "." + parti[1]).encode()):
            raise TokenNonValido()
        ora = self._now()

        def numero(x) -> Optional[float]:
            return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e12 else None

        exp, iat, auth = numero(corpo.get("exp")), numero(corpo.get("iat")), numero(corpo.get("auth_time"))
        sub = corpo.get("sub")
        if (exp is None or iat is None or auth is None or not exp > ora or iat > ora + TOLLERANZA_S
                or auth > ora + TOLLERANZA_S
                or corpo.get("aud") != self.progetto
                or corpo.get("iss") != "https://securetoken.google.com/" + self.progetto
                or not isinstance(sub, str) or not 0 < len(sub) <= SUB_MAX):
            raise TokenNonValido()
        # a token obtained after a sign-in: the anonymous sign-in (anyone, no credential) is not one
        accesso = corpo.get("firebase")
        provider = accesso.get("sign_in_provider") if isinstance(accesso, dict) else None
        if not isinstance(provider, str) or not provider or provider == "anonymous":
            raise TokenNonValido()
        return sub
