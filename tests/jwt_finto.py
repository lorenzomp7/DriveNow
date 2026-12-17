"""Chiavi RSA giocattolo e ID token Firebase finti per i test (nessuna rete, nessun valore reale).

La coppia RSA di 1024 bit nasce da un seme fisso (Miller-Rabin in Python puro, circa un secondo, una volta per sessione):
vale solo nei test."""
import base64
import hashlib
import json
import random
from functools import lru_cache

PROGETTO = "progetto-di-prova"
ALTRO_PROGETTO = "altro-progetto-di-prova"
PREFISSO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")


def _primo(n: int, rng: random.Random) -> bool:
    if n % 2 == 0:
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(24):
        x = pow(rng.randrange(2, n - 2), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _genera_primo(bit: int, rng: random.Random) -> int:
    while True:
        n = rng.getrandbits(bit) | (1 << (bit - 1)) | (1 << (bit - 2)) | 1
        if _primo(n, rng):
            return n


@lru_cache(maxsize=None)
def coppia(seme: str = "uno"):
    """(n, e, d) di 1024 bit."""
    rng = random.Random("chiave-finta-" + seme)
    while True:
        p, q = _genera_primo(512, rng), _genera_primo(512, rng)
        if p == q:
            continue
        n, e = p * q, 65537
        phi = (p - 1) * (q - 1)
        if n.bit_length() == 1024 and phi % e:
            return n, e, pow(e, -1, phi)


def b64(dati: bytes) -> str:
    return base64.urlsafe_b64encode(dati).rstrip(b"=").decode()


def firma_pkcs1(messaggio: bytes, n: int, d: int) -> bytes:
    k = (n.bit_length() + 7) // 8
    t = PREFISSO_SHA256 + hashlib.sha256(messaggio).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")


def jwk(kid: str = "k1", seme: str = "uno") -> dict:
    n, e, _ = coppia(seme)
    return {"kty": "RSA", "alg": "RS256", "use": "sig", "kid": kid,
            "n": b64(n.to_bytes((n.bit_length() + 7) // 8, "big")), "e": b64(e.to_bytes(3, "big"))}


def token(ora: float, progetto: str = PROGETTO, kid: str = "k1", alg: str = "RS256", seme: str = "uno",
          sub: str = "utente-finto-abc123", **payload) -> str:
    """ID token Firebase finto firmato con la chiave giocattolo; ``payload`` sovrascrive i campi (None = campo assente)."""
    corpo = {"iss": "https://securetoken.google.com/" + progetto, "aud": progetto, "auth_time": int(ora) - 100,
             "iat": int(ora) - 100, "exp": int(ora) + 3500, "sub": sub, "user_id": sub,
             "email": "persona.finta@esempio.invalid",
             "firebase": {"sign_in_provider": "google.com", "identities": {}}}
    corpo.update(payload)
    corpo = {k: v for k, v in corpo.items() if v is not None}
    testa = {"alg": alg, "kid": kid, "typ": "JWT"}
    firmato = b64(json.dumps(testa).encode()) + "." + b64(json.dumps(corpo).encode())
    n, _, d = coppia(seme)
    return firmato + "." + b64(firma_pkcs1(firmato.encode(), n, d) if alg == "RS256" else b"x" * 128)
