"""Bundled sample IP geolocation + reputation DB (SPEC AUTH-06, FRD-09). Demo only. Headers X-Demo-Geo / X-Demo-IP let a
presenter simulate travel from the browser."""
from __future__ import annotations

SAMPLE_GEO = [
    # prefix, country, city, lat, lon
    ("127.", "US", "New York", 40.71, -74.0), ("::1", "US", "New York", 40.71, -74.0), ("10.", "US", "New York", 40.71, -74.0),
    ("192.168.", "US", "New York", 40.71, -74.0), ("172.16.", "US", "Chicago", 41.88, -87.63),
    ("203.0.113.", "RU", "Moscow", 55.75, 37.62), ("198.51.100.", "NG", "Lagos", 6.52, 3.38),
    ("192.0.2.", "GB", "London", 51.5, -0.12), ("100.64.", "IN", "Mumbai", 19.07, 72.88), ("45.", "SG", "Singapore", 1.35, 103.82),
    ("185.220.", "DE", "Frankfurt", 50.11, 8.68),
]
# IP reputation: Tor exits / known proxies in the sample list
BAD_IP_PREFIXES = ["185.220.", "203.0.113.", "198.51.100."]
COUNTRY_CENTROIDS = {"US": (39.8, -98.6, "New York"), "GB": (51.5, -0.12, "London"), "DE": (50.11, 8.68, "Frankfurt"),
                     "IN": (19.07, 72.88, "Mumbai"), "SG": (1.35, 103.82, "Singapore"), "RU": (55.75, 37.62, "Moscow"),
                     "NG": (6.52, 3.38, "Lagos"), "CN": (31.2, 121.5, "Shanghai"), "BR": (-23.5, -46.6, "Sao Paulo"),
                     "AE": (25.2, 55.27, "Dubai"), "KP": (39.0, 125.7, "Pyongyang")}


def lookup(ip: str | None, demo_geo: str | None = None) -> dict:
    if demo_geo and demo_geo.upper() in COUNTRY_CENTROIDS:
        lat, lon, city = COUNTRY_CENTROIDS[demo_geo.upper()]
        return {"country": demo_geo.upper(), "city": city, "lat": lat, "lon": lon, "ip": ip, "bad_reputation": demo_geo.upper() in ("RU", "NG", "KP")}
    ip = ip or ""
    for prefix, country, city, lat, lon in SAMPLE_GEO:
        if ip.startswith(prefix):
            return {"country": country, "city": city, "lat": lat, "lon": lon, "ip": ip, "bad_reputation": any(ip.startswith(b) for b in BAD_IP_PREFIXES)}
    return {"country": "US", "city": "New York", "lat": 40.71, "lon": -74.0, "ip": ip, "bad_reputation": False}


def distance_km(a: dict, b: dict) -> float:
    from math import asin, cos, radians, sin, sqrt

    lat1, lon1, lat2, lon2 = map(radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * asin(sqrt(h))


def parse_ua(ua: str | None) -> dict:
    ua = ua or ""
    browser = "Edge" if "Edg/" in ua else "Chrome" if "Chrome" in ua else "Firefox" if "Firefox" in ua else "Safari" if "Safari" in ua else "Browser"
    os_ = "Windows" if "Windows" in ua else "macOS" if "Mac OS" in ua else "Linux" if "Linux" in ua else "Android" if "Android" in ua else "iOS" if "iPhone" in ua else "Unknown OS"
    return {"browser": browser, "os": os_}
