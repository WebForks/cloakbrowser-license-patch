import unittest

from cloakbrowser_open.aes_gcm import (
    AESGCMError,
    aes_ecb_encrypt_block,
    aes_gcm_decrypt,
)


class TestAESGCM(unittest.TestCase):
    def test_aes256_fips197_vector(self):
        key = bytes(range(32))
        pt = bytes.fromhex("00112233445566778899aabbccddeeff")
        self.assertEqual(
            aes_ecb_encrypt_block(key, pt).hex(),
            "8ea2b7ca516745bfeafc49904b496089",
        )

    def test_gcm_empty_plaintext_nist(self):
        key = b"\x00" * 32
        nonce = b"\x00" * 12
        tag = bytes.fromhex("530f8afbc74536b9a963b4f1c4cb738b")
        self.assertEqual(aes_gcm_decrypt(key, nonce, tag, backend="python"), b"")

    def test_gcm_block_plaintext_nist(self):
        key = b"\x00" * 32
        nonce = b"\x00" * 12
        data = bytes.fromhex(
            "cea7403d4d606b6e074ec5d3baf39d18"
            "d0d1c8a799996bf0265b98b5d48ab919"
        )
        self.assertEqual(
            aes_gcm_decrypt(key, nonce, data, backend="python"),
            b"\x00" * 16,
        )

    def test_gcm_tamper_detected(self):
        key = b"\x00" * 32
        nonce = b"\x00" * 12
        data = bytearray(bytes.fromhex(
            "cea7403d4d606b6e074ec5d3baf39d18"
            "d0d1c8a799996bf0265b98b5d48ab919"
        ))
        data[0] ^= 0x01
        with self.assertRaises(AESGCMError):
            aes_gcm_decrypt(key, nonce, bytes(data), backend="python")

    def test_bad_key_length(self):
        with self.assertRaises(ValueError):
            aes_gcm_decrypt(b"\x00" * 16, b"\x00" * 12, b"\x00" * 32)


if __name__ == "__main__":
    unittest.main()
