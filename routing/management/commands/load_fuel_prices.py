import csv
import time
from pathlib import Path

import geonamescache
import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from routing.models import FuelStation
from routing.services.planning import reload_stations

OPEN_METEO_URL = "https://geocoding-api.open-meteo.com/v1/search"


def build_geonames_index() -> dict[tuple[str, str], tuple[float, float]]:
    """Build a city/state to coordinates lookup from geonamescache."""
    gc = geonamescache.GeonamesCache()
    index: dict[tuple[str, str], tuple[float, float, int]] = {}
    for city in gc.get_cities().values():
        if city["countrycode"] != "US":
            continue
        key = (city["name"].upper(), city["admin1code"])
        population = city.get("population") or 0
        existing = index.get(key)
        if existing is None or population > existing[2]:
            index[key] = (city["latitude"], city["longitude"], population)
    return {key: (lat, lon) for key, (lat, lon, _) in index.items()}


def build_state_names() -> dict[str, str]:
    """Map state codes to full state names."""
    gc = geonamescache.GeonamesCache()
    return {code: data["name"] for code, data in gc.get_us_states().items()}


def geocode_with_open_meteo(
    city: str, state: str, state_names: dict[str, str]
) -> tuple[float, float] | None:
    """Geocode a city/state pair using Open-Meteo when geonamescache has no match."""
    state_name = state_names.get(state.upper(), state)
    try:
        response = requests.get(
            OPEN_METEO_URL,
            params={"name": city, "count": 10, "countryCode": "US"},
            timeout=10,
        )
        response.raise_for_status()
        results = response.json().get("results") or []
    except requests.RequestException:
        return None

    for result in results:
        admin1 = (result.get("admin1") or "").lower()
        if admin1 == state_name.lower():
            return result["latitude"], result["longitude"]

    if len(results) == 1:
        return results[0]["latitude"], results[0]["longitude"]
    return None


class Command(BaseCommand):
    help = "Load fuel station prices from CSV into the database"

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            default=str(settings.BASE_DIR / "data" / "fuel-prices.csv"),
            help="Path to fuel prices CSV file",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Clear existing fuel stations before loading",
        )

    def handle(self, *args, **options):
        """Read the CSV, geocode stations, and save them to the database."""
        csv_path = Path(options["csv"])
        if not csv_path.exists():
            self.stderr.write(self.style.ERROR(f"CSV not found: {csv_path}"))
            return

        if options["clear"]:
            deleted, _ = FuelStation.objects.all().delete()
            self.stdout.write(f"Deleted {deleted} existing stations")

        geonames_index = build_geonames_index()
        state_names = build_state_names()
        geocode_cache: dict[tuple[str, str], tuple[float, float] | None] = {}
        stations_to_create: dict[tuple[int, str, str], dict] = {}

        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                opis_id = int(row["OPIS Truckstop ID"])
                name = row["Truckstop Name"].strip()
                address = row["Address"].strip()
                city = " ".join(row["City"].split())
                state = row["State"].strip().upper()
                price = float(row["Retail Price"])

                key = (opis_id, city, state)
                existing = stations_to_create.get(key)
                if existing is None or price < existing["retail_price"]:
                    stations_to_create[key] = {
                        "opis_id": opis_id,
                        "name": name,
                        "address": address,
                        "city": city,
                        "state": state,
                        "retail_price": price,
                    }

        created = 0
        skipped = 0
        open_meteo_calls = 0

        for station in stations_to_create.values():
            cache_key = (station["city"].upper(), station["state"])
            if cache_key not in geocode_cache:
                coords = geonames_index.get(cache_key)
                if coords is None:
                    coords = geocode_with_open_meteo(
                        station["city"], station["state"], state_names
                    )
                    open_meteo_calls += 1
                    if open_meteo_calls % 50 == 0:
                        time.sleep(0.2)
                geocode_cache[cache_key] = coords

            coords = geocode_cache[cache_key]
            if coords is None:
                skipped += 1
                continue

            FuelStation.objects.create(
                opis_id=station["opis_id"],
                name=station["name"],
                address=station["address"],
                city=station["city"],
                state=station["state"],
                retail_price=station["retail_price"],
                latitude=coords[0],
                longitude=coords[1],
            )
            created += 1

        reload_stations()
        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded {created} fuel stations ({skipped} skipped, "
                f"{open_meteo_calls} Open-Meteo lookups)"
            )
        )
