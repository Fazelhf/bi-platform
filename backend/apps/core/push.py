"""
Web Push — a notification that reaches the phone or the desktop itself, with
the app closed.

Every row written to `core.Notification` passes through `enqueue` (see
`NotificationQuerySet`), so nothing that notifies people has to know this file
exists. The browser vendor's push service (Google, Mozilla, Apple, Microsoft)
carries the message to the device; it is encrypted to the device's own key
(RFC 8291), so the carrier cannot read it, and signed with ours (VAPID, RFC
8292), so nobody else can send in our name.

Nothing to configure: the signing key is derived from SECRET_KEY, so every
process has the same one and none is stored. Changing SECRET_KEY changes it;
each device notices on its next visit and subscribes again.

Sending happens after the transaction commits, on a small thread pool: a
request never waits for Google. The pool is joined when a process exits, so
the reminder cron finishes its sends too.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.db import connection, transaction

logger = logging.getLogger(__name__)

#: The push services browsers use. The endpoint comes from the client and this
#: server POSTs to it, so anything else is refused.
PUSH_HOSTS = ("googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")
#: A device that is off gets the message if it comes back within a day.
TTL_SECONDS = 24 * 60 * 60
#: A push service that could not be reached is left alone this long, so a
#: broadcast during an outage does not queue hundreds of timeouts.
HOST_REST = 60

#: The heading a notification carries on the device, by what it is about.
TITLES = {
    "office.Event": "تقویم", "office.Calendar": "تقویم", "office.Letter": "اتوماسیون اداری",
    "office.Task": "وظایف", "orders.OrderSheet": "سفارش‌ها و تولید", "adminpanel.Broadcast": "پیام مدیریت",
}
DEFAULT_TITLE = "اعلان جدید"

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_down: dict[str, float] = {}


class PushError(Exception):
    """A push that was not accepted. `status` 0: the service was not reached."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"{status} {detail}".strip())
        self.status = status

    @property
    def gone(self) -> bool:
        """The device unsubscribed or removed the app: forget it."""
        return self.status in (404, 410)


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def _point(key) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


# ---------------------------------------------------------------- our identity
@lru_cache(maxsize=2)
def _vapid_key(secret: str) -> ec.EllipticCurvePrivateKey:
    # 48 bytes reduced to a 32-byte scalar: no measurable bias, never zero.
    seed = int.from_bytes(_hkdf(b"bi-platform", secret.encode(), b"webpush-vapid-v1", 48), "big")
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    return ec.derive_private_key(seed % (order - 1) + 1, ec.SECP256R1())


def public_key() -> str:
    """What the browser subscribes with (`applicationServerKey`)."""
    return b64(_point(_vapid_key(settings.SECRET_KEY).public_key()))


def _authorization(endpoint: str) -> str:
    url = urlsplit(endpoint)
    token = jwt.encode(
        {"aud": f"{url.scheme}://{url.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": settings.WEBPUSH_CONTACT},
        _vapid_key(settings.SECRET_KEY), algorithm="ES256",
    )
    return f"vapid t={token}, k={public_key()}"


# ---------------------------------------------------------------- one message
def valid_endpoint(endpoint: str) -> bool:
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError:
        return False
    host = url.hostname or ""
    return (url.scheme == "https" and port in (None, 443) and not url.username
            and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS))


def valid_keys(p256dh: str, auth: str) -> bool:
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(p256dh))
        return len(unb64(auth)) == 16
    except (ValueError, TypeError):
        return False


def encrypt(plain: bytes, p256dh: str, auth: str, *, salt: bytes | None = None, private=None) -> bytes:
    """RFC 8291 `aes128gcm`. `salt` and `private` are fixed only by the test vector."""
    salt = salt or os.urandom(16)
    private = private or ec.generate_private_key(ec.SECP256R1())
    device = unb64(p256dh)
    mine = _point(private.public_key())
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device))
    ikm = _hkdf(unb64(auth), shared, b"WebPush: info\0" + device + mine, 32)
    key = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine
    return header + AESGCM(key).encrypt(nonce, plain + b"\x02", None)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send(endpoint: str, p256dh: str, auth: str, payload: dict) -> None:
    """Hand one message to the device's push service; PushError if it was not taken."""
    handlers = [_NoRedirect()]
    if settings.WEBPUSH_PROXY:
        handlers.append(urllib.request.ProxyHandler({"https": settings.WEBPUSH_PROXY}))
    request = urllib.request.Request(
        endpoint, method="POST", data=encrypt(json.dumps(payload, ensure_ascii=False).encode(), p256dh, auth),
        headers={
            "Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm",
            "TTL": str(TTL_SECONDS),
            # Wakes a phone that is dozing instead of waiting for it to be picked up.
            "Urgency": "high",
            "Authorization": _authorization(endpoint),
        },
    )
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=settings.WEBPUSH_TIMEOUT):
            pass
    except urllib.error.HTTPError as exc:
        raise PushError(exc.code, exc.read(200).decode("utf-8", "replace")) from exc
    except OSError as exc:  # URLError, timeouts, resets
        raise PushError(0, str(exc)) from exc


# ---------------------------------------------------------------- every notification
def payload_for(n) -> dict:
    return {"id": n.pk, "title": TITLES.get(n.target_label, DEFAULT_TITLE), "body": n.message}


def enqueue(notifications) -> None:
    """Push these once their transaction commits. Never raises: the bell already has them."""
    rows = [n for n in notifications if n.pk]
    if rows:
        transaction.on_commit(lambda: _dispatch(rows), robust=True)


def _dispatch(rows) -> None:
    from apps.core.models import PushSubscription

    devices: dict[int, list] = {}
    for s in (PushSubscription.objects.filter(user_id__in={n.recipient_id for n in rows}, user__is_active=True)
              .exclude(user__security__is_locked=True)):
        devices.setdefault(s.user_id, []).append(s)
    for n in rows:
        for s in devices.get(n.recipient_id, ()):
            _executor().submit(_deliver, s.pk, s.endpoint, s.p256dh, s.auth, payload_for(n))


def _executor() -> ThreadPoolExecutor:
    # Made on first use, not at import: Passenger forks after importing, and
    # threads do not survive a fork.
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webpush")
        return _pool


def _deliver(pk: int, endpoint: str, p256dh: str, auth: str, payload: dict) -> None:
    host = urlsplit(endpoint).netloc
    try:
        for attempt in (1, 2):
            if _down.get(host, 0) > time.monotonic():
                return
            try:
                return send(endpoint, p256dh, auth, payload)
            except PushError as exc:
                if exc.gone:
                    return forget(pk)
                if exc.status or attempt == 2:
                    if not exc.status:
                        _down[host] = time.monotonic() + HOST_REST
                    logger.warning("push via %s failed: %s", host, exc)
                    return
    except Exception:  # A thread's exception is otherwise lost without a trace.
        logger.exception("push via %s failed", host)


def forget(pk: int) -> None:
    from apps.core.models import PushSubscription

    try:
        PushSubscription.objects.filter(pk=pk).delete()
    finally:
        # This thread's own connection; nothing else would ever close it.
        if threading.current_thread().name.startswith("webpush"):
            connection.close()
