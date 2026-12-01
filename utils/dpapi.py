"""
Windows DPAPI wrapper for encrypting secrets at rest (no external deps).

Used to protect the per-session MSAL token caches stored in finops.db
(auth_sessions.token_cache). Ciphertext is tied to the Windows account
running the backend (user scope): a copied finops.db cannot be decrypted
on another machine or under another account.

OPERATIONAL NOTE: changing the Windows service account running uvicorn
makes existing ciphertext undecryptable — users simply re-login (sessions
are treated as expired). Watch for `dpapi_decrypt_failed` log events.

Format: "enc1:" + base64(DPAPI blob). Values without the prefix are
returned unchanged by unprotect() (lazy migration of pre-encryption rows:
they re-encrypt on the next token refresh).

Non-Windows platforms have no DPAPI: protect() returns plaintext and logs
a one-time warning. The production deployment is Windows-only.
"""
import base64
import sys

from utils.applog import get_logger

log = get_logger("dpapi")

_PREFIX = "enc1:"
_WARNED_NO_DPAPI = False

if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01

    def _blob_to_bytes(blob) -> bytes:
        data = ctypes.string_at(blob.pbData, blob.cbData)
        _kernel32.LocalFree(blob.pbData)
        return data

    def _dpapi_protect(data: bytes) -> bytes:
        # buf held in a local so the backing memory provably outlives the call
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DATA_BLOB()
        if not _crypt32.CryptProtectData(ctypes.byref(blob_in), None, None, None, None,
                                         _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)):
            raise OSError("CryptProtectData failed")
        del buf
        return _blob_to_bytes(blob_out)

    def _dpapi_unprotect(data: bytes) -> bytes:
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DATA_BLOB()
        if not _crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                           _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)):
            raise OSError("CryptUnprotectData failed")
        del buf
        return _blob_to_bytes(blob_out)

    DPAPI_AVAILABLE = True
else:
    DPAPI_AVAILABLE = False


def protect(value: str) -> str:
    """Encrypt a string for at-rest storage. Fail-secure on Windows: a DPAPI
    error raises (callers must NOT silently store plaintext instead)."""
    if value is None or value == "":
        return value
    if not DPAPI_AVAILABLE:
        global _WARNED_NO_DPAPI
        if not _WARNED_NO_DPAPI:
            _WARNED_NO_DPAPI = True
            log.warning("dpapi_unavailable", extra={"evt": {
                "platform": sys.platform,
                "note": "token caches stored UNENCRYPTED — Windows-only secure mode"}})
        return value
    try:
        return _PREFIX + base64.b64encode(_dpapi_protect(value.encode("utf-8"))).decode("ascii")
    except OSError as e:
        log.error("dpapi_encrypt_failed", extra={"evt": {"err": str(e)[:120]}})
        raise


def unprotect(value: str):
    """Decrypt a protect()ed string.

    - No "enc1:" prefix -> returned unchanged (legacy plaintext row).
    - Valid ciphertext  -> plaintext.
    - Corrupt ciphertext / wrong Windows account / non-Windows -> None
      (callers treat the session as expired; the user re-logs-in).
    """
    if not value or not value.startswith(_PREFIX):
        return value
    if not DPAPI_AVAILABLE:
        log.error("dpapi_decrypt_failed", extra={"evt": {"err": "DPAPI unavailable on this platform"}})
        return None
    try:
        raw = base64.b64decode(value[len(_PREFIX):], validate=True)
        return _dpapi_unprotect(raw).decode("utf-8")
    except (OSError, ValueError) as e:
        log.error("dpapi_decrypt_failed", extra={"evt": {"err": str(e)[:120]}})
        return None
