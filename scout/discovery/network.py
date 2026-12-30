"""Bounded public HTTP transport shared by the page parser and Chromium."""

import ipaddress
import re
import socket
from dataclasses import dataclass
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit, urlunsplit

import tldextract
import urllib3

from .search import Budget, retry_seconds

_SUFFIX = tldextract.TLDExtract(
    cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True
)
_AUTH = re.compile(
    r"/(?:login|sign[-_]?in|sign[-_]?up|register|logout|captcha|oauth|authorize|"
    r"checkout|unsubscribe|delete|activate)(?:[./?_-]|$)",
    re.IGNORECASE,
)


class Blocked(ValueError):
    """A destination, response or requested operation outside public collection."""


def public_url(url: str, *, asset: bool = False) -> str:
    """Syntactic checks only. Every network hop also requires a pinned public IP."""
    if not url or len(url) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise Blocked("Invalid URL")
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username is not None:
        raise Blocked("Invalid origin")
    if u.port not in (None, 443 if u.scheme == "https" else 80):
        raise Blocked("Unsupported port")
    host = u.hostname.lower().rstrip(".").encode("idna").decode("ascii")
    if (
        not re.fullmatch(r"[a-z0-9.-]{3,253}", host)
        or not _SUFFIX(host).top_domain_under_public_suffix
    ):
        raise Blocked("Public domain required")
    if _AUTH.search(u.path) or u.path.startswith("//"):
        raise Blocked("Non-public path")
    # Evidence URLs never preserve query credentials, tracking parameters or fragments.
    return urlunsplit((u.scheme, host, u.path or "/", u.query if asset else "", ""))


def site(url: str) -> str:
    return _SUFFIX(urlsplit(url).hostname or "").top_domain_under_public_suffix


def homepage(website: str) -> str:
    url = website.strip()
    return public_url(url if "://" in url else f"https://{url}")


def canonical_domain(website: str) -> str:
    try:
        host = urlsplit(homepage(website)).hostname
        # Keep tenant subdomains. A shared path-based host is not a company ID.
        if host in ("sites.google.com", "github.com", "www.linkedin.com", "linkedin.com"):
            return ""
        return host.removeprefix("www.")
    except (ValueError, UnicodeError):
        return ""


def public_ip(host: str) -> str:
    addresses = [
        ipaddress.ip_address(info[4][0])
        for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    ]
    for address in addresses:
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or str(address) == "168.63.129.16"
            or (address.version == 6 and (address.sixtofour or address.teredo))
        ):
            raise Blocked("Non-public address")
    if not addresses:
        raise Blocked("Unresolved host")
    return str(min(addresses, key=lambda addr: addr.version))


@dataclass(frozen=True)
class Document:
    url: str
    body: bytes
    content_type: str
    status: int = 200
    location: str = ""
    retry_after: str = ""


def _download(url: str, address: str, timeout: float) -> Document:
    """Connect to the vetted IP, checking TLS against the original DNS name."""
    u = urlsplit(url)
    path = urlunsplit(("", "", u.path, u.query, ""))
    if u.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(
            address,
            server_hostname=u.hostname,
            assert_hostname=u.hostname,
            cert_reqs="CERT_REQUIRED",
        )
    else:
        pool = urllib3.HTTPConnectionPool(address)
    deadline = monotonic() + timeout
    with (
        pool,
        pool.request(
            "GET",
            path,
            headers={
                "Host": u.hostname,
                "User-Agent": "LH2Scout/1.0 (public partnership research)",
                "Accept-Encoding": "identity",
                "Accept-Language": "en",
            },
            assert_same_host=False,
            redirect=False,
            retries=False,
            timeout=urllib3.Timeout(total=timeout, connect=min(timeout, 4)),
            preload_content=False,
        ) as response,
    ):
        body = bytearray()
        if response.status == 200:
            for block in response.stream(32_768, decode_content=True):
                body.extend(block)
                if len(body) > 3_000_000 or monotonic() > deadline:
                    raise Blocked("Response limit exceeded")
        return Document(
            url,
            bytes(body),
            response.headers.get("Content-Type", ""),
            response.status,
            response.headers.get("Location", ""),
            response.headers.get("Retry-After", ""),
        )


def fetch(
    url: str, budget: Budget, *, browser: bool = False, asset: bool = False, allowed_site: str = ""
) -> Document:
    """Validate and count every navigation, redirect and source retry explicitly."""
    retried = False
    for _ in range(5):
        url = public_url(url, asset=asset)
        host = urlsplit(url).hostname
        if allowed_site and site(url) != allowed_site:
            raise Blocked("Unexpected publisher")
        if budget.limited_until.get(host, 0) > monotonic():
            raise Blocked("Rate limited")
        if not asset:
            budget.visit(browser)
        if budget.remaining() < 0.1:
            raise TimeoutError
        try:
            address = public_ip(host)
            result = _download(url, address, min(budget.remaining(), 2.5 if asset else 7))
        except (OSError, urllib3.exceptions.HTTPError) as exc:
            raise Blocked("Source timeout or network error") from exc
        if result.status == 200:
            if not asset and not result.content_type.lower().startswith(
                ("text/html", "application/xhtml+xml", "text/plain")
            ):
                raise Blocked("Unsupported page format")
            return result
        if result.status in (301, 302, 303, 307, 308) and result.location:
            url = urljoin(url, result.location)
            continue
        if result.status in (429, 502, 503, 504):
            delay = max(0.25, retry_seconds(result.retry_after))
            budget.limited_until[host] = monotonic() + delay
            budget.retry_after = max(budget.retry_after, min(delay, 86400))
            if not asset and not retried and delay <= min(3, budget.remaining()):
                budget.failures.append(f"Source HTTP {result.status}")
                retried = True
                sleep(delay)
                continue
        raise Blocked(f"Source HTTP {result.status}")
    raise Blocked("Redirect limit reached")
