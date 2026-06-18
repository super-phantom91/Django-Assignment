import math

from routing.models import FuelStation

MPG = 10
MAX_RANGE_MILES = 500
TANK_GALLONS = MAX_RANGE_MILES / MPG
REFUEL_BUFFER_MILES = 30
STATION_SEARCH_RADIUS_MILES = 75
_GRID_SIZE = 0.5

_stations: list[dict] | None = None
_station_grid: dict[tuple[int, int], list[dict]] | None = None


class FuelPlanningError(Exception):
    pass


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the distance in miles between two points."""
    lat1_r, lon1_r = math.radians(lat1), math.radians(lon1)
    lat2_r, lon2_r = math.radians(lat2), math.radians(lon2)
    dlat = lat2_r - lat1_r
    dlon = lon2_r - lon1_r
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(dlon / 2) ** 2
    return 2 * 3958.8 * math.asin(math.sqrt(a))


def _grid_key(lat: float, lon: float) -> tuple[int, int]:
    """Map a coordinate to a grid cell."""
    return int(lat / _GRID_SIZE), int(lon / _GRID_SIZE)


def _load_stations() -> tuple[list[dict], dict[tuple[int, int], list[dict]]]:
    """Load stations from the database and build a spatial grid."""
    stations = list(
        FuelStation.objects.values(
            "id", "opis_id", "name", "address", "city", "state",
            "retail_price", "latitude", "longitude",
        )
    )
    grid: dict[tuple[int, int], list[dict]] = {}
    for station in stations:
        key = _grid_key(station["latitude"], station["longitude"])
        grid.setdefault(key, []).append(station)
    return stations, grid


def reload_stations() -> None:
    """Clear cached stations so the next lookup reloads from the database."""
    global _stations, _station_grid
    _stations = None
    _station_grid = None


def _get_station_data() -> tuple[list[dict], dict[tuple[int, int], list[dict]]]:
    """Return cached stations and their spatial grid."""
    global _stations, _station_grid
    if _stations is None:
        _stations, _station_grid = _load_stations()
    return _stations, _station_grid


def find_cheapest_station_near(lat: float, lon: float) -> dict | None:
    """Find the cheapest fuel station within the search radius."""
    _, grid = _get_station_data()
    if not grid:
        return None

    lat_span = int(STATION_SEARCH_RADIUS_MILES / 69.0 / _GRID_SIZE) + 1
    lon_span = int(STATION_SEARCH_RADIUS_MILES / (69.0 * max(math.cos(math.radians(lat)), 0.1)) / _GRID_SIZE) + 1
    base_lat, base_lon = _grid_key(lat, lon)

    best = None
    best_price = float("inf")
    best_distance = float("inf")

    for lat_i in range(base_lat - lat_span, base_lat + lat_span + 1):
        for lon_i in range(base_lon - lon_span, base_lon + lon_span + 1):
            for station in grid.get((lat_i, lon_i), ()):
                distance = haversine_miles(lat, lon, station["latitude"], station["longitude"])
                if distance > STATION_SEARCH_RADIUS_MILES:
                    continue

                price = station["retail_price"]
                if price < best_price or (price == best_price and distance < best_distance):
                    best = station
                    best_price = price
                    best_distance = distance

    return best


def _simplify_coordinates(coordinates: list[list[float]], min_step_miles: float = 0.5) -> list[list[float]]:
    """Drop route points that are very close together."""
    if len(coordinates) <= 2:
        return coordinates

    simplified = [coordinates[0]]
    last_lon, last_lat = coordinates[0]

    for lon, lat in coordinates[1:]:
        if haversine_miles(last_lat, last_lon, lat, lon) >= min_step_miles:
            simplified.append([lon, lat])
            last_lon, last_lat = lon, lat

    if simplified[-1] != coordinates[-1]:
        simplified.append(coordinates[-1])
    return simplified


def build_route_profile(coordinates: list[list[float]]) -> list[dict]:
    """Build mile markers along the route."""
    coordinates = _simplify_coordinates(coordinates)
    if not coordinates:
        return []

    profile = [{"lon": coordinates[0][0], "lat": coordinates[0][1], "distance_miles": 0.0}]
    total = 0.0
    for i in range(1, len(coordinates)):
        lon1, lat1 = coordinates[i - 1]
        lon2, lat2 = coordinates[i]
        total += haversine_miles(lat1, lon1, lat2, lon2)
        profile.append({"lon": lon2, "lat": lat2, "distance_miles": total})
    return profile


def interpolate_route_point(profile: list[dict], mile_marker: float) -> dict:
    """Get the route point at a given mile marker."""
    if mile_marker <= 0:
        return profile[0]
    if mile_marker >= profile[-1]["distance_miles"]:
        return profile[-1]

    for i in range(1, len(profile)):
        if profile[i]["distance_miles"] >= mile_marker:
            prev = profile[i - 1]
            curr = profile[i]
            span = curr["distance_miles"] - prev["distance_miles"]
            if span == 0:
                return curr
            ratio = (mile_marker - prev["distance_miles"]) / span
            return {
                "lon": prev["lon"] + ratio * (curr["lon"] - prev["lon"]),
                "lat": prev["lat"] + ratio * (curr["lat"] - prev["lat"]),
                "distance_miles": mile_marker,
            }
    return profile[-1]


def plan_fuel_stops(route_geometry: dict) -> tuple[list[dict], float, float]:
    """Pick fuel stops along the route and return stops, cost, and gallons."""
    profile = build_route_profile(route_geometry["coordinates"])
    if len(profile) < 2:
        raise FuelPlanningError("Route geometry is too short to plan fuel stops")

    total_distance = profile[-1]["distance_miles"]
    total_gallons = total_distance / MPG

    position = 0.0
    range_remaining = MAX_RANGE_MILES
    fuel_stops = []
    total_cost = 0.0

    while position < total_distance - 0.01:
        if total_distance - position <= range_remaining:
            break

        refuel_mile = position + range_remaining - REFUEL_BUFFER_MILES
        refuel_point = interpolate_route_point(profile, refuel_mile)
        station = find_cheapest_station_near(refuel_point["lat"], refuel_point["lon"])
        if station is None:
            raise FuelPlanningError(
                f"No fuel station found within search radius near mile {refuel_mile:.1f}"
            )

        gallons = TANK_GALLONS
        cost = round(gallons * station["retail_price"], 2)
        total_cost += cost

        fuel_stops.append(
            {
                "mile_marker": round(refuel_mile, 1),
                "gallons": gallons,
                "cost_usd": cost,
                "price_per_gallon": station["retail_price"],
                "station": {
                    "id": station["id"],
                    "opis_id": station["opis_id"],
                    "name": station["name"],
                    "address": station["address"],
                    "city": station["city"],
                    "state": station["state"],
                },
                "location": {
                    "type": "Point",
                    "coordinates": [station["longitude"], station["latitude"]],
                },
            }
        )

        position = refuel_mile
        range_remaining = MAX_RANGE_MILES

    return fuel_stops, round(total_cost, 2), round(total_gallons, 2)


def build_map_geojson(route_geometry: dict, fuel_stops: list[dict]) -> dict:
    """Build a GeoJSON map with the route line and fuel stop markers."""
    features = [
        {
            "type": "Feature",
            "properties": {"type": "route"},
            "geometry": route_geometry,
        }
    ]
    for index, stop in enumerate(fuel_stops, start=1):
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "type": "fuel_stop",
                    "stop_number": index,
                    "name": stop["station"]["name"],
                    "price_per_gallon": stop["price_per_gallon"],
                    "cost_usd": stop["cost_usd"],
                    "mile_marker": stop["mile_marker"],
                },
                "geometry": stop["location"],
            }
        )
    return {"type": "FeatureCollection", "features": features}
