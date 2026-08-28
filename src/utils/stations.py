"""Registry of the only four stations this system is allowed to trade (paper) on.

Coordinates are the physical station coordinates (used later for Open-Meteo
ensemble queries) — NOT city centroids.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Station:
    icao: str
    name: str
    city: str
    timezone: str  # IANA tz of the station, used only in resolution logic
    lat: float
    lon: float


STATIONS: dict[str, Station] = {
    "KNYC": Station("KNYC", "Central Park, NY", "NYC", "America/New_York", 40.7794, -73.9692),
    "KMDW": Station("KMDW", "Chicago Midway Intl", "Chicago", "America/Chicago", 41.7861, -87.7522),
    "KORD": Station("KORD", "Chicago O'Hare Intl", "Chicago", "America/Chicago", 41.9602, -87.9316),
    "KLAX": Station("KLAX", "Los Angeles Intl", "Los Angeles", "America/Los_Angeles", 33.9382, -118.3866),
    "KMIA": Station("KMIA", "Miami Intl", "Miami", "America/New_York", 25.7906, -80.3164),
}

# Phrases that unambiguously identify a station inside market rules text.
# A bare city name is NOT enough (Chicago alone could be KMDW or KORD),
# so bare-city markets are flagged UNPARSEABLE by the rules parser.
STATION_PHRASES: dict[str, str] = {
    "KNYC": "KNYC",
    "CENTRAL PARK": "KNYC",
    "KMDW": "KMDW",
    "MIDWAY": "KMDW",
    "KORD": "KORD",
    "O'HARE": "KORD",
    "OHARE": "KORD",
    "KLAX": "KLAX",
    "LOS ANGELES INTERNATIONAL": "KLAX",
    "LAX": "KLAX",
    "KMIA": "KMIA",
    "MIAMI INTERNATIONAL": "KMIA",
}
