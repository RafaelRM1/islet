"""Weather from Open-Meteo: no account, no key. Nothing is requested until a city is set."""
import json
import time
import urllib.parse
import urllib.request

CODES = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog", 51: "Light drizzle", 53: "Drizzle",
         55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain", 65: "Heavy rain",
         66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow", 80: "Light showers",
         81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm", 96: "Thunderstorm, hail",
         99: "Thunderstorm, hail"}
REFRESH, RETRY = 20 * 60, 2 * 60


def _get(base, **query):
    req = urllib.request.Request(f"{base}?{urllib.parse.urlencode(query)}", headers={"User-Agent": "islet"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read(1_000_000))


def find_city(name):
    results = _get("https://geocoding-api.open-meteo.com/v1/search", name=name, count=1, format="json").get("results")
    if not results:
        return None
    c = results[0]
    # About 1 km is plenty for weather, so that is all the service gets to know.
    return {"name": c["name"], "lat": round(c["latitude"], 2), "lon": round(c["longitude"], 2),
            "unit": "fahrenheit" if c.get("country_code") == "US" else "celsius"}


class Weather:
    def __init__(self, config):
        self.config = config
        self.data = None
        self.next = 0

    def reset(self):
        self.data, self.next = None, 0

    def read(self):
        city = self.config.get("weather")
        if not city:
            return None
        if time.time() >= self.next:
            try:
                r = _get("https://api.open-meteo.com/v1/forecast", latitude=city["lat"], longitude=city["lon"],
                         current="temperature_2m,weather_code", daily="temperature_2m_max,temperature_2m_min",
                         temperature_unit=city["unit"], timezone="auto", forecast_days=1)
                self.data = {"city": city["name"], "temp": round(r["current"]["temperature_2m"]),
                             "text": CODES.get(r["current"]["weather_code"], ""),
                             "high": round(r["daily"]["temperature_2m_max"][0]), "low": round(r["daily"]["temperature_2m_min"][0]),
                             "at": time.time()}
                self.next = time.time() + REFRESH
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                self.next = time.time() + RETRY
        if self.data and time.time() - self.data["at"] > 3 * 3600:
            self.data = None  # too old to show as current
        return self.data or {"city": city["name"], "temp": None}
