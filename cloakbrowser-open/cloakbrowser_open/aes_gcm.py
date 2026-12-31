"""Dependency-free AES-256-GCM decryption.

The package avoids requiring a native crypto wheel: a small pure-Python
AES-256/GHASH implementation is included and used when ``cryptography`` is not
installed. If ``cryptography`` is available, ``backend="auto"`` uses it for
speed; pass ``backend="python"`` to exercise the pure implementation.
"""

from __future__ import annotations

from typing import Literal

Backend = Literal["auto", "python", "cryptography"]

__all__ = ["AESGCMError", "aes_gcm_decrypt", "aes_ecb_encrypt_block"]


class AESGCMError(ValueError):
    """Raised when authentication fails or inputs are malformed."""


def _xtime(a: int) -> int:
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


def _gmul(a: int, b: int) -> int:
    out = 0
    while b:
        if b & 1:
            out ^= a
        a = _xtime(a)
        b >>= 1
    return out


def _rotl8(x: int, n: int) -> int:
    return ((x << n) | (x >> (8 - n))) & 0xFF


def _make_sbox() -> tuple[int, ...]:
    # Multiplicative inverse in GF(2^8) followed by the AES affine transform.
    inv = [0] * 256
    for x in range(1, 256):
        # x^254 = x^-1 in GF(2^8)
        r, base, exp = 1, x, 254
        while exp:
            if exp & 1:
                r = _gmul(r, base)
            base = _gmul(base, base)
            exp >>= 1
        inv[x] = r
    out = []
    for x in range(256):
        b = inv[x]
        s = b ^ _rotl8(b, 1) ^ _rotl8(b, 2) ^ _rotl8(b, 3) ^ _rotl8(b, 4) ^ 0x63
        out.append(s)
    return tuple(out)


_SBOX = _make_sbox()


def _make_t_tables(sbox: tuple[int, ...]) -> tuple[tuple[int, ...], ...]:
    te0, te1, te2, te3 = [], [], [], []
    for s in sbox:
        s2 = _xtime(s)
        s3 = s2 ^ s
        te0.append((s2 << 24) | (s << 16) | (s << 8) | s3)
        te1.append((s3 << 24) | (s2 << 16) | (s << 8) | s)
        te2.append((s << 24) | (s3 << 16) | (s2 << 8) | s)
        te3.append((s << 24) | (s << 16) | (s3 << 8) | s2)
    return tuple(te0), tuple(te1), tuple(te2), tuple(te3)


_TE0, _TE1, _TE2, _TE3 = _make_t_tables(_SBOX)


def _expand_key_256(key: bytes) -> list[int]:
    if len(key) != 32:
        raise ValueError("AES-256 requires a 32-byte key")
    nk, nr = 8, 14
    w = [int.from_bytes(key[4 * i : 4 * i + 4], "big") for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = w[i - 1]
        if i % nk == 0:
            temp = ((temp << 8) | (temp >> 24)) & 0xFFFFFFFF
            temp = (
                (_SBOX[(temp >> 24) & 0xFF] << 24)
                | (_SBOX[(temp >> 16) & 0xFF] << 16)
                | (_SBOX[(temp >> 8) & 0xFF] << 8)
                | _SBOX[temp & 0xFF]
            )
            temp ^= rcon << 24
            rcon = _xtime(rcon)
        elif i % nk == 4:
            temp = (
                (_SBOX[(temp >> 24) & 0xFF] << 24)
                | (_SBOX[(temp >> 16) & 0xFF] << 16)
                | (_SBOX[(temp >> 8) & 0xFF] << 8)
                | _SBOX[temp & 0xFF]
            )
        w.append(w[i - nk] ^ temp)
    return w


def _encrypt_block_words(w: list[int], block: bytes) -> bytes:
    if len(block) != 16:
        raise ValueError("AES block must be 16 bytes")
    t0 = int.from_bytes(block[0:4], "big") ^ w[0]
    t1 = int.from_bytes(block[4:8], "big") ^ w[1]
    t2 = int.from_bytes(block[8:12], "big") ^ w[2]
    t3 = int.from_bytes(block[12:16], "big") ^ w[3]
    te0, te1, te2, te3 = _TE0, _TE1, _TE2, _TE3
    for rnd in range(1, 14):
        rk = w[4 * rnd : 4 * rnd + 4]
        s0 = (
            te0[(t0 >> 24) & 0xFF]
            ^ te1[(t1 >> 16) & 0xFF]
            ^ te2[(t2 >> 8) & 0xFF]
            ^ te3[t3 & 0xFF]
            ^ rk[0]
        )
        s1 = (
            te0[(t1 >> 24) & 0xFF]
            ^ te1[(t2 >> 16) & 0xFF]
            ^ te2[(t3 >> 8) & 0xFF]
            ^ te3[t0 & 0xFF]
            ^ rk[1]
        )
        s2 = (
            te0[(t2 >> 24) & 0xFF]
            ^ te1[(t3 >> 16) & 0xFF]
            ^ te2[(t0 >> 8) & 0xFF]
            ^ te3[t1 & 0xFF]
            ^ rk[2]
        )
        s3 = (
            te0[(t3 >> 24) & 0xFF]
            ^ te1[(t0 >> 16) & 0xFF]
            ^ te2[(t1 >> 8) & 0xFF]
            ^ te3[t2 & 0xFF]
            ^ rk[3]
        )
        t0, t1, t2, t3 = s0, s1, s2, s3
    rk = w[56:60]
    sb = _SBOX
    o0 = (
        (sb[(t0 >> 24) & 0xFF] << 24)
        | (sb[(t1 >> 16) & 0xFF] << 16)
        | (sb[(t2 >> 8) & 0xFF] << 8)
        | sb[t3 & 0xFF]
    ) ^ rk[0]
    o1 = (
        (sb[(t1 >> 24) & 0xFF] << 24)
        | (sb[(t2 >> 16) & 0xFF] << 16)
        | (sb[(t3 >> 8) & 0xFF] << 8)
        | sb[t0 & 0xFF]
    ) ^ rk[1]
    o2 = (
        (sb[(t2 >> 24) & 0xFF] << 24)
        | (sb[(t3 >> 16) & 0xFF] << 16)
        | (sb[(t0 >> 8) & 0xFF] << 8)
        | sb[t1 & 0xFF]
    ) ^ rk[2]
    o3 = (
        (sb[(t3 >> 24) & 0xFF] << 24)
        | (sb[(t0 >> 16) & 0xFF] << 16)
        | (sb[(t1 >> 8) & 0xFF] << 8)
        | sb[t2 & 0xFF]
    ) ^ rk[3]
    return o0.to_bytes(4, "big") + o1.to_bytes(4, "big") + o2.to_bytes(4, "big") + o3.to_bytes(4, "big")


def aes_ecb_encrypt_block(key: bytes, block: bytes) -> bytes:
    """Encrypt one 16-byte block with AES-256 (for tests/verification)."""
    return _encrypt_block_words(_expand_key_256(key), block)


def _gf128_mul(x: int, y: int) -> int:
    # GCM field multiplication (MSB-first bit order, R = 0xE1 << 120).
    z = 0
    v = y
    r = 0xE1 << 120
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ r
        else:
            v >>= 1
    return z


def _ghash(h: int, aad: bytes, ciphertext: bytes) -> int:
    y = 0
    for data in (aad, ciphertext):
        for i in range(0, len(data), 16):
            block = data[i : i + 16]
            if len(block) < 16:
                block = block + b"\x00" * (16 - len(block))
            y = _gf128_mul(y ^ int.from_bytes(block, "big"), h)
    lengths = (len(aad) * 8).to_bytes(8, "big") + (len(ciphertext) * 8).to_bytes(8, "big")
    return _gf128_mul(y ^ int.from_bytes(lengths, "big"), h)


def _decrypt_python(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
    if len(nonce) != 12:
        raise ValueError("only 96-bit (12-byte) GCM nonces are supported")
    if len(data) < 16:
        raise AESGCMError("ciphertext too short to contain a GCM tag")
    ciphertext, tag = data[:-16], data[-16:]
    w = _expand_key_256(key)
    h = int.from_bytes(_encrypt_block_words(w, b"\x00" * 16), "big")
    j0 = nonce + b"\x00\x00\x00\x01"
    expected_tag = (_ghash(h, aad, ciphertext) ^ int.from_bytes(
        _encrypt_block_words(w, j0), "big"
    )).to_bytes(16, "big")
    if not _constant_time_compare(tag, expected_tag):
        raise AESGCMError("GCM authentication failed")
    out = bytearray()
    ctr = 1
    for i in range(0, len(ciphertext), 16):
        ctr = (ctr + 1) & 0xFFFFFFFF
        stream = _encrypt_block_words(w, nonce + (ctr if ctr else 1).to_bytes(4, "big"))
        chunk = ciphertext[i : i + 16]
        out.extend(a ^ b for a, b in zip(chunk, stream))
    return bytes(out)


def _constant_time_compare(a: bytes, b: bytes) -> bool:
    if len(a) != len(b):
        return False
    diff = 0
    for x, y in zip(a, b):
        diff |= x ^ y
    return diff == 0


def _decrypt_cryptography(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        return AESGCM(key).decrypt(nonce, data, aad if aad else None)
    except Exception as exc:  # noqa: BLE001 - normalize backend errors
        raise AESGCMError(f"GCM authentication failed: {exc}") from exc


def aes_gcm_decrypt(
    key: bytes,
    nonce: bytes,
    data: bytes,
    aad: bytes = b"",
    *,
    backend: Backend = "auto",
) -> bytes:
    """Decrypt AES-256-GCM *data* (ciphertext with 16-byte tag appended).

    Raises ``AESGCMError`` on tag mismatch or malformed input.
    """
    if len(key) != 32:
        raise ValueError("AES-256-GCM requires a 32-byte key")
    if len(nonce) != 12:
        raise ValueError("only 12-byte nonces are supported")
    if backend == "cryptography":
        return _decrypt_cryptography(key, nonce, data, aad)
    if backend == "python":
        return _decrypt_python(key, nonce, data, aad)
    if backend != "auto":
        raise ValueError(f"unknown backend: {backend}")
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return _decrypt_python(key, nonce, data, aad)
    return _decrypt_cryptography(key, nonce, data, aad)
