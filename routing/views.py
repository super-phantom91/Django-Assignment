import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from routing.services.api import GeocodingError, RoutingError, geocode_locations, get_route
from routing.services.planning import (
    MAX_RANGE_MILES,
    MPG,
    FuelPlanningError,
    build_map_geojson,
    plan_fuel_stops,
)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def route_view(request):
    """Plan a route with fuel stops from start and finish locations."""
    if request.method == "GET":
        return JsonResponse(
            {
                "message": "POST start and finish US locations to plan a route with fuel stops.",
                "example": {"start": "New York, NY", "finish": "Los Angeles, CA"},
            }
        )

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    start = (payload.get("start") or "").strip()
    finish = (payload.get("finish") or "").strip()
    if not start or not finish:
        return JsonResponse(
            {"error": "Both 'start' and 'finish' locations are required"},
            status=400,
        )

    try:
        (start_lat, start_lon), (end_lat, end_lon) = geocode_locations(start, finish)
        route = get_route(start_lat, start_lon, end_lat, end_lon)
        fuel_stops, total_fuel_cost, total_gallons = plan_fuel_stops(route["geometry"])
        map_geojson = build_map_geojson(route["geometry"], fuel_stops)
    except (GeocodingError, RoutingError, FuelPlanningError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "start": {"query": start, "coordinates": [start_lon, start_lat]},
            "finish": {"query": finish, "coordinates": [end_lon, end_lat]},
            "route": {
                "distance_miles": round(route["distance_miles"], 1),
                "duration_hours": round(route["duration_seconds"] / 3600, 1),
                "geometry": route["geometry"],
            },
            "vehicle": {"mpg": MPG, "max_range_miles": MAX_RANGE_MILES},
            "fuel_stops": fuel_stops,
            "total_gallons_consumed": total_gallons,
            "total_fuel_cost_usd": total_fuel_cost,
            "map": map_geojson,
        }
    )
