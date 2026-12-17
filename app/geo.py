"""Geography helpers: Hyderabad hospitals, incident hotspots and a simple ETA model.

Hospital names are fictional; coordinates are real Hyderabad localities so the map looks right.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

INJURY_TYPES = ["head", "trauma", "cardiac", "burns", "ortho"]
INJURY_LABELS = {
    "head": "Head injury",
    "trauma": "Polytrauma / road crash",
    "cardiac": "Cardiac event",
    "burns": "Burns",
    "ortho": "Fracture / orthopaedic",
}


@dataclass(frozen=True)
class Hospital:
    id: str
    name: str
    lat: float
    lon: float
    capabilities: tuple[str, ...]
    corridor: str  # the approach road that dominates travel time into this hospital
    beds: int = 20


@dataclass(frozen=True)
class Hotspot:
    id: str
    name: str
    lat: float
    lon: float
    weight: float = 1.0  # relative crash frequency


HOSPITALS: list[Hospital] = [
    Hospital("hcm", "Hitech City Multispeciality", 17.4483, 78.3741, ("trauma", "cardiac", "head", "ortho"), "Biodiversity flyover"),
    Hospital("gtc", "Gachibowli Trauma Centre", 17.4401, 78.3489, ("trauma", "head", "ortho", "burns"), "ORR Gachibowli exit"),
    Hospital("kgh", "Kukatpally General Hospital", 17.4948, 78.3996, ("trauma", "ortho", "cardiac", "head"), "JNTU road"),
    Hospital("ams", "Ameerpet Medical Sciences", 17.4375, 78.4482, ("cardiac", "head", "trauma", "burns"), "Panjagutta junction"),
    Hospital("lbc", "LB Nagar Care Hospital", 17.3457, 78.5522, ("cardiac", "trauma", "ortho"), "LB Nagar ring road"),
    Hospital("sec", "Secunderabad City Hospital", 17.4399, 78.4983, ("trauma", "burns", "ortho", "head"), "Paradise circle"),
    Hospital("mgc", "Mehdipatnam General & Cardiac", 17.3950, 78.4400, ("cardiac", "trauma", "head"), "Mehdipatnam rythu bazar"),
    Hospital("uph", "Uppal Public Hospital", 17.4058, 78.5591, ("trauma", "ortho", "burns", "cardiac"), "Uppal X roads"),
]
HOSPITALS_BY_ID = {h.id: h for h in HOSPITALS}

HOTSPOTS: list[Hotspot] = [
    Hotspot("gachibowli", "Gachibowli flyover", 17.4435, 78.3625, 1.6),
    Hotspot("kondapur", "Kondapur junction", 17.4600, 78.3640, 1.2),
    Hotspot("madhapur", "Madhapur Cyber Towers", 17.4504, 78.3810, 1.2),
    Hotspot("miyapur", "Miyapur X roads", 17.4960, 78.3570, 1.0),
    Hotspot("kphb", "KPHB colony", 17.4850, 78.3910, 1.0),
    Hotspot("jubilee", "Jubilee Hills check post", 17.4310, 78.4090, 1.0),
    Hotspot("panjagutta", "Panjagutta", 17.4260, 78.4500, 1.1),
    Hotspot("begumpet", "Begumpet", 17.4440, 78.4670, 0.8),
    Hotspot("mehdipatnam", "Mehdipatnam", 17.3920, 78.4380, 1.0),
    Hotspot("lbnagar", "LB Nagar", 17.3500, 78.5480, 1.2),
    Hotspot("uppal", "Uppal", 17.4010, 78.5590, 0.9),
    Hotspot("secunderabad", "Secunderabad station", 17.4340, 78.5010, 0.9),
    Hotspot("narsingi", "Narsingi ORR", 17.3850, 78.3560, 0.8),
    Hotspot("kompally", "Kompally", 17.5360, 78.4870, 0.6),
]
HOTSPOTS_BY_ID = {h.id: h for h in HOTSPOTS}

AMBULANCE_KMPH = 32.0  # free-flow average for an ambulance in city traffic
ROAD_FACTOR = 1.35  # straight-line -> road distance


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def base_eta_min(lat: float, lon: float, hospital: Hospital) -> float:
    """Free-flow ETA in minutes. This is all a 'map-only' dispatcher knows."""
    km = haversine_km(lat, lon, hospital.lat, hospital.lon) * ROAD_FACTOR
    return round(km / AMBULANCE_KMPH * 60 + 2.0, 1)  # +2 min load/unload


def time_band(ts: datetime) -> str:
    h = ts.hour
    if h >= 22 or h < 6:
        return "night"
    if h < 11:
        return "morning"
    if h < 17:
        return "day"
    return "evening"


BAND_LABELS = {"night": "Night (10pm-6am)", "morning": "Morning peak (6-11am)", "day": "Daytime (11am-5pm)", "evening": "Evening peak (5-10pm)"}


@dataclass
class Call:
    id: str
    ts: datetime
    lat: float
    lon: float
    location: str
    injury: str
    severity: int  # 1 (minor) .. 5 (critical)
    caller_note: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def band(self) -> str:
        return time_band(self.ts)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "ts": self.ts.isoformat(),
            "lat": self.lat,
            "lon": self.lon,
            "location": self.location,
            "injury": self.injury,
            "injury_label": INJURY_LABELS[self.injury],
            "severity": self.severity,
            "band": self.band,
            "band_label": BAND_LABELS[self.band],
            "caller_note": self.caller_note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Call":
        return cls(
            id=d["id"],
            ts=datetime.fromisoformat(d["ts"]),
            lat=float(d["lat"]),
            lon=float(d["lon"]),
            location=d.get("location", "Unknown"),
            injury=d["injury"],
            severity=int(d.get("severity", 3)),
            caller_note=d.get("caller_note", ""),
        )


def candidate_hospitals(call: Call, max_km: float = 18.0) -> list[Hospital]:
    """Hospitals that can treat this injury type and are within range."""
    out = [
        h
        for h in HOSPITALS
        if call.injury in h.capabilities and haversine_km(call.lat, call.lon, h.lat, h.lon) <= max_km
    ]
    out.sort(key=lambda h: base_eta_min(call.lat, call.lon, h))
    return out
