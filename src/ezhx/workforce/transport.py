# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Standard-library RS256 JWT signing and no-redirect HTTPS transport.

Replaces PyJWT, cryptography and requests so ezhx stays free of third-party
runtime dependencies while preserving exact RS256 and strict HTTP behaviour.
"""

import base64
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request

# DER prefix for DigestInfo(SHA-256) per RFC 8017 Section 9.2.
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
# OID 1.2.840.113549.1.1.1 (rsaEncryption)
_RSA_OID = bytes.fromhex("2a864886f70d010101")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _der_read(data: bytes, pos: int):
    if pos >= len(data):
        raise ValueError("Truncated DER data")
    tag = data[pos]
    pos += 1
    if pos >= len(data):
        raise ValueError("Truncated DER length")
    first = data[pos]
    pos += 1
    if first < 0x80:
        length = first
    else:
        count = first & 0x7F
        if count == 0 or pos + count > len(data):
            raise ValueError("Invalid DER length")
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    end = pos + length
    if end > len(data):
        raise ValueError("DER element extends past input")
    return tag, data[pos:end], end


def _der_sequence(data: bytes):
    tag, content, end = _der_read(data, 0)
    if tag != 0x30 or end != len(data):
        raise ValueError("Expected DER SEQUENCE")
    items, pos = [], 0
    while pos < len(content):
        item_tag, item_val, pos = _der_read(content, pos)
        items.append((item_tag, item_val))
    return items


def _der_int(tag: int, value: bytes) -> int:
    if tag != 0x02 or not value:
        raise ValueError("Expected DER INTEGER")
    return int.from_bytes(value, "big", signed=True)


def parse_rsa_private_key(pem_text: str) -> tuple[int, int]:
    """Return (modulus n, private exponent d) from a PKCS#1 or PKCS#8 PEM key."""
    lines = [line.strip() for line in pem_text.strip().splitlines() if line.strip()]
    header = next((i for i, line in enumerate(lines) if line.startswith("-----BEGIN ") and "PRIVATE KEY-----" in line), None)
    footer = next((i for i, line in enumerate(lines) if line.startswith("-----END ") and "PRIVATE KEY-----" in line), None)
    if header is None or footer is None or footer <= header + 1:
        raise ValueError("Unsupported or malformed PEM private key")
    if "ENCRYPTED" in lines[header]:
        raise ValueError("Encrypted private keys are not supported")
    der = base64.b64decode("".join(lines[header + 1:footer]))
    items = _der_sequence(der)

    # PKCS#8 PrivateKeyInfo: SEQUENCE { version INT, algId SEQUENCE, privateKey OCTET STRING, ... }
    if len(items) >= 3 and items[0][0] == 0x02 and items[1][0] == 0x30 and items[2][0] == 0x04:
        alg_items = _der_sequence(b"\x30" + _encode_len(len(items[1][1])) + items[1][1])
        if not alg_items or alg_items[0] != (0x06, _RSA_OID):
            raise ValueError("Private key is not an RSA key")
        items = _der_sequence(items[2][1])

    # PKCS#1 RSAPrivateKey: SEQUENCE { version, n, e, d, p, q, dP, dQ, qInv, ... }
    if len(items) < 4:
        raise ValueError("Malformed RSA private key")
    n = _der_int(*items[1])
    d = _der_int(*items[3])
    if n <= 0 or d <= 0:
        raise ValueError("Invalid RSA private key parameters")
    return n, d


def _encode_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def sign_rs256_jwt(payload: dict, private_key_pem: str) -> str:
    """Create an RS256-signed JWT matching PyJWT/RFC 7519."""
    n, d = parse_rsa_private_key(private_key_pem)
    k = (n.bit_length() + 7) // 8
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{body}".encode("ascii")

    digest = hashlib.sha256(signing_input).digest()
    t = _SHA256_DIGEST_INFO + digest
    ps_len = k - len(t) - 3
    if ps_len < 8:
        raise ValueError("RSA key modulus too small for RS256")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    signature = pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")
    return f"{header}.{body}.{_b64url(signature)}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# ProxyHandler({}) matches requests.Session.trust_env = False (ignores proxy/netrc env vars).
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class HttpResponse:
    """Minimal response wrapper matching the subset of requests.Response used by Workforce."""

    def __init__(self, status_code: int, headers, content: bytes = b"", raw=None):
        self.status_code = status_code
        self.headers = headers
        self.content = content
        self._raw = raw

    def json(self):
        return json.loads(self.content.decode("utf-8"))

    def iter_content(self, chunk_size=65536):
        if self._raw is None:
            if self.content:
                yield self.content
            return
        while True:
            chunk = self._raw.read(chunk_size)
            if not chunk:
                break
            yield chunk

    def close(self):
        if self._raw is not None:
            try:
                self._raw.close()
            finally:
                self._raw = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def http_request(method: str, url: str, *, headers=None, params=None, json_body=None,
                 form_body=None, timeout: int = 30, stream: bool = False) -> HttpResponse:
    """Send an HTTP request without following redirects or trusting proxy env vars."""
    if params:
        query = urllib.parse.urlencode(params, doseq=True)
        url = f"{url}{'&' if '?' in url else '?'}{query}"
    req_headers = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    request = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        resp = _OPENER.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        if stream:
            return HttpResponse(error.code, error.headers, raw=error)
        try:
            body = error.read()
        finally:
            error.close()
        return HttpResponse(error.code, error.headers, content=body)
    if stream:
        return HttpResponse(resp.status, resp.headers, raw=resp)
    try:
        body = resp.read()
    finally:
        resp.close()
    return HttpResponse(resp.status, resp.headers, content=body)
