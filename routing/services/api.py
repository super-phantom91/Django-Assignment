from concurrent.futures import ThreadPoolExecutor

import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
USER_AGENT = "FuelRouteAssessment/1.0"

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT})


class GeocodingError(Exception):
    pass


class RoutingError(Exception):
    pass


def geocode_us_location(location: str) -> tuple[float, float]:
    """Turn a US place name into latitude and longitude."""
    query = location.strip()
    if not query.lower().endswith(("usa", "united states")):
        query = f"{query}, USA"

    response = _session.get(
        NOMINATIM_URL,
        params={"q": query, "format": "json", "limit": 1, "countrycodes": "us"},
        timeout=10,
    )
    response.raise_for_status()
    results = response.json()
    if not results:
        raise GeocodingError(f"Could not geocode location: {location}")

    return float(results[0]["lat"]), float(results[0]["lon"])


def geocode_locations(start: str, finish: str) -> tuple[tuple[float, float], tuple[float, float]]:
    """Geocode start and finish at the same time."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        start_future = pool.submit(geocode_us_location, start)
        finish_future = pool.submit(geocode_us_location, finish)
        return start_future.result(), finish_future.result()


def get_route(start_lat: float, start_lon: float, end_lat: float, end_lon: float) -> dict:
    """Fetch driving distance, duration, and route geometry from OSRM."""
    coordinates = f"{start_lon},{start_lat};{end_lon},{end_lat}"
    response = _session.get(
        f"{OSRM_URL}/{coordinates}",
        params={"overview": "full", "geometries": "geojson", "steps": "false"},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()

    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(data.get("message", "Unable to calculate route"))

    route = data["routes"][0]
    return {
        "distance_miles": route["distance"] / 1609.344,
        "duration_seconds": route["duration"],
        "geometry": route["geometry"],
    }
