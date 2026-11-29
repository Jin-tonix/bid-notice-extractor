# 공개 서비스용 URL 안전 검사: 내부망·로컬·메타데이터 주소로 향하는 요청(SSRF)을 막는다
import ipaddress
import socket
from urllib.parse import urlparse


def _blocked_ip(ip: "ipaddress.IPv4Address | ipaddress.IPv6Address") -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _blocked_ip(ip.ipv4_mapped)
        if ip in ipaddress.ip_network("64:ff9b::/96"):  # NAT64: 마지막 32비트가 IPv4
            return _blocked_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip.sixtofour is not None:
            return _blocked_ip(ip.sixtofour)
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified or not ip.is_global)


def is_public_url(url: object, strict: bool = False) -> bool:
    if not isinstance(url, str) or not url:
        return False
    raw = url.strip()
    if "\\" in raw:
        return False
    p = urlparse(raw)
    host = p.hostname
    if p.scheme not in ("http", "https") or not host:
        return False
    if strict:
        if p.username is not None or p.password is not None or "@" in p.netloc:
            return False
        try:
            port = p.port
        except ValueError:
            return False
        if port not in (None, 80, 443):
            return False
    if host.lower() in ("localhost", "metadata.google.internal") or host.lower().endswith((".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        if _blocked_ip(ipaddress.ip_address(info[4][0])):
            return False
    return True
