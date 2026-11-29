# 공개 서비스용 URL 안전 검사: 내부망·로컬·메타데이터 주소로 향하는 요청(SSRF)을 막는다
import ipaddress
import socket
from urllib.parse import urlparse


def is_public_url(url: object) -> bool:
    if not isinstance(url, str) or not url:
        return False
    p = urlparse(url.strip())
    host = p.hostname
    if p.scheme not in ("http", "https") or not host:
        return False
    if host.lower() in ("localhost", "metadata.google.internal") or host.lower().endswith((".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True
