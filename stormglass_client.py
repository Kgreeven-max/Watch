"""
Stormglass.io Surf Data Client
===============================
Replacement for the defunct Magic Seaweed API.

Stormglass provides all the surf data the Weret watch originally displayed:
  - Swell height & direction
  - Wind speed & direction
  - Water temperature
  - Tide data
  - Air pressure

Free tier: 10 requests/day (enough for periodic updates).
Sign up at https://stormglass.io to get your API key.
"""

import requests
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Optional


@dataclass
class SurfConditions:
    """Current surf conditions for a spot."""
    swell_height: float = 0.0       # meters
    swell_direction: float = 0.0    # degrees (0-360)
    swell_period: float = 0.0       # seconds
    wind_speed: float = 0.0         # m/s
    wind_direction: float = 0.0     # degrees (0-360)
    water_temp: float = 0.0         # celsius
    air_temp: float = 0.0           # celsius
    tide_height: float = 0.0        # meters
    pressure: float = 0.0           # hPa
    timestamp: str = ""

    def summary(self) -> str:
        """Human-readable summary of conditions."""
        wind_kts = self.wind_speed * 1.944  # m/s to knots
        swell_ft = self.swell_height * 3.281  # meters to feet

        lines = [
            f"  Swell:  {self.swell_height:.1f}m ({swell_ft:.1f}ft) @ {self.swell_period:.0f}s "
            f"from {_compass(self.swell_direction)}",
            f"  Wind:   {self.wind_speed:.1f}m/s ({wind_kts:.0f}kts) "
            f"from {_compass(self.wind_direction)}",
            f"  Water:  {self.water_temp:.1f}°C ({self.water_temp * 9/5 + 32:.0f}°F)",
            f"  Tide:   {self.tide_height:+.2f}m",
        ]
        return "\n".join(lines)


class StormglassClient:
    """Client for the Stormglass.io marine weather API."""

    BASE_URL = "https://api.stormglass.io/v2"

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.headers = {"Authorization": api_key}

    def get_surf_conditions(self, lat: float, lng: float) -> Optional[SurfConditions]:
        """
        Fetch current surf conditions for a location.

        Args:
            lat: Latitude (e.g., 32.867 for Scripps Pier, San Diego)
            lng: Longitude (e.g., -117.257)

        Returns:
            SurfConditions or None if the request fails.
        """
        params = {
            "lat": lat,
            "lng": lng,
            "params": ",".join([
                "swellHeight", "swellDirection", "swellPeriod",
                "windSpeed", "windDirection",
                "waterTemperature", "airTemperature",
                "pressure",
            ]),
        }

        try:
            resp = requests.get(
                f"{self.BASE_URL}/weather/point",
                params=params,
                headers=self.headers,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            # Find the closest forecast hour to now
            now = datetime.now(timezone.utc)
            hours = data.get("hours", [])
            if not hours:
                return None

            closest = min(hours, key=lambda h: abs(
                datetime.fromisoformat(h["time"].replace("Z", "+00:00")) - now
            ).total_seconds())

            return SurfConditions(
                swell_height=_avg(closest.get("swellHeight", [])),
                swell_direction=_avg(closest.get("swellDirection", [])),
                swell_period=_avg(closest.get("swellPeriod", [])),
                wind_speed=_avg(closest.get("windSpeed", [])),
                wind_direction=_avg(closest.get("windDirection", [])),
                water_temp=_avg(closest.get("waterTemperature", [])),
                air_temp=_avg(closest.get("airTemperature", [])),
                pressure=_avg(closest.get("pressure", [])),
                timestamp=closest.get("time", ""),
            )

        except requests.RequestException as e:
            print(f"  Error fetching surf data: {e}")
            return None

    def get_tide(self, lat: float, lng: float) -> Optional[float]:
        """Fetch current tide height for a location."""
        params = {"lat": lat, "lng": lng}

        try:
            resp = requests.get(
                f"{self.BASE_URL}/tide/sea-level/point",
                params=params,
                headers=self.headers,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            hours = data.get("data", [])
            if not hours:
                return None

            now = datetime.now(timezone.utc)
            closest = min(hours, key=lambda h: abs(
                datetime.fromisoformat(h["time"].replace("Z", "+00:00")) - now
            ).total_seconds())

            return closest.get("sg", 0.0)

        except requests.RequestException as e:
            print(f"  Error fetching tide data: {e}")
            return None


def _avg(sources: list) -> float:
    """Average all data source values for a parameter."""
    if not sources:
        return 0.0
    if isinstance(sources, (int, float)):
        return float(sources)
    if isinstance(sources, list) and len(sources) > 0:
        if isinstance(sources[0], dict):
            vals = [v for s in sources for v in s.values() if isinstance(v, (int, float))]
            return sum(vals) / len(vals) if vals else 0.0
        return sum(sources) / len(sources)
    return 0.0


def _compass(degrees: float) -> str:
    """Convert degrees to compass direction."""
    dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    idx = round(degrees / 22.5) % 16
    return f"{dirs[idx]} ({degrees:.0f}°)"
