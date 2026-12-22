"""Recognises the software behind a page that was already fetched.

Nothing here sends a request, and no paths such as /admin are ever guessed: an
exposed panel is only noticed when it is what the host's own start page shows.
"""

from __future__ import annotations

import base64
import re

from .models import Response

# Technology -> (place, pattern). Places: a header name, "cookie" or "body".
_SIGNS: list[tuple[str, str, str]] = [
    ("nginx", "server", r"nginx"), ("Apache", "server", r"apache"), ("IIS", "server", r"iis"),
    ("Caddy", "server", r"caddy"), ("LiteSpeed", "server", r"litespeed"),
    ("Cloudflare", "server", r"cloudflare"), ("Fastly", "x-served-by", r"cache-"),
    ("CloudFront", "via", r"cloudfront"), ("Vercel", "server", r"vercel"),
    ("Netlify", "server", r"netlify"), ("GitHub Pages", "server", r"github\.com"),
    ("PHP", "x-powered-by", r"php"), ("ASP.NET", "x-powered-by", r"asp\.net"),
    ("Express", "x-powered-by", r"express"), ("Next.js", "x-powered-by", r"next\.js"),
    ("PHP", "cookie", r"phpsessid"), ("Laravel", "cookie", r"laravel_session"),
    ("Django", "cookie", r"csrftoken"), ("Java", "cookie", r"jsessionid"),
    ("ASP.NET", "cookie", r"asp\.net_sessionid"),
    ("WordPress", "body", r"/wp-(content|includes)/"), ("Drupal", "x-generator", r"drupal"),
    ("Joomla", "body", r"/media/jui/|content=\"joomla"), ("Shopify", "body", r"cdn\.shopify\.com"),
    ("Next.js", "body", r"/_next/static/"), ("Nuxt", "body", r"/_nuxt/"),
    ("React", "body", r"data-reactroot|react-dom"), ("Discourse", "body", r"discourse-"),
    ("Ghost", "body", r"content=\"ghost"),
]

# Management interfaces that usually should not be reachable by everybody.
_PANELS: list[tuple[str, str]] = [
    ("phpMyAdmin", r"phpmyadmin"), ("Grafana", r"<title>\s*grafana"), ("Kibana", r"<title>\s*(kibana|elastic)"),
    ("Jenkins", r"\[jenkins\]|<title>[^<]*jenkins"), ("Portainer", r"<title>\s*portainer"),
    ("Prometheus", r"<title>\s*prometheus"), ("Adminer", r"<title>[^<]*adminer"),
    ("cPanel", r"<title>[^<]*cpanel"), ("Plesk", r"<title>[^<]*plesk"), ("Webmin", r"<title>[^<]*webmin"),
    ("pgAdmin", r"<title>\s*pgadmin"), ("RabbitMQ", r"<title>\s*rabbitmq"),
    ("Traefik", r"<title>\s*traefik"), ("Argo CD", r"<title>\s*argo ?cd"),
    ("SonarQube", r"<title>\s*sonarqube"), ("Zabbix", r"<title>[^<]*zabbix"),
    ("Kubernetes Dashboard", r"<title>\s*kubernetes dashboard"),
    ("directory listing", r"<title>\s*(index of /|directory listing)"),
    ("login page", r"<input[^>]+type=[\"']?password"),
]


def technologies(response: Response) -> list[str]:
    found = []
    for name, place, pattern in _SIGNS:
        text = response.text[:300_000] if place == "body" else \
            response.headers.get("set-cookie" if place == "cookie" else place, "")
        if text and name not in found and re.search(pattern, text, re.I):
            found.append(name)
    match = re.search(r"<meta[^>]+name=[\"']generator[\"'][^>]+content=[\"']([^\"'<>]{2,60})",
                      response.text[:100_000], re.I)
    if match and not any(name.lower() in match[1].lower() for name in found):
        found.append(match[1].strip())
    return found


def panel(response: Response) -> str:
    text = response.text[:300_000]
    return next((name for name, pattern in _PANELS if re.search(pattern, text, re.I)), "")


def icon_path(html: str) -> str:
    """The page's icon, or the usual place when it does not name one."""
    for tag in re.findall(r"<link\b[^>]*>", html[:200_000], re.I):
        if re.search(r"rel=[\"']?(shortcut )?icon\b", tag, re.I):
            match = re.search(r"href=[\"']?([^\"'\s>]+)", tag, re.I)
            if match and not match[1].startswith("data:"):
                return match[1]
    return "/favicon.ico"


def favicon_hash(data: bytes) -> int:
    """The number that Shodan's `http.favicon.hash` uses."""
    return murmur3(base64.encodebytes(data))


def murmur3(data: bytes) -> int:
    """MurmurHash3, x86 32-bit, seed 0, as a signed number."""
    mask, h = 0xFFFFFFFF, 0

    def scramble(k: int) -> int:
        k = k * 0xCC9E2D51 & mask
        return ((k << 15 | k >> 17) & mask) * 0x1B873593 & mask

    whole = len(data) // 4 * 4
    for i in range(0, whole, 4):
        h ^= scramble(int.from_bytes(data[i:i + 4], "little"))
        h = ((h << 13 | h >> 19) & mask) * 5 + 0xE6546B64 & mask
    if len(data) > whole:
        h ^= scramble(int.from_bytes(data[whole:], "little"))
    h ^= len(data)
    h = (h ^ h >> 16) * 0x85EBCA6B & mask
    h = (h ^ h >> 13) * 0xC2B2AE35 & mask
    h ^= h >> 16
    return h - (1 << 32) if h >> 31 else h
