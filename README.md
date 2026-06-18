# Fuel Route API

Django API that plans a US driving route and recommends cost-effective fuel stops along the way.

## Setup

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py load_fuel_prices
python manage.py runserver
```

## API

### `POST /api/route/`

```json
{
  "start": "New York, NY",
  "finish": "Los Angeles, CA"
}
```

Returns route geometry, fuel stops, total cost, and a combined map.

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d "{\"start\": \"Chicago, IL\", \"finish\": \"Denver, CO\"}"
```

## Project structure

```
routing/
  services/
    api.py       # Nominatim + OSRM calls
    planning.py  # fuel stops, station lookup, map
  management/commands/load_fuel_prices.py
data/fuel-prices.csv
```

## Fuel stop logic

1. Vehicle starts with a full tank (500-mile range, 10 MPG).
2. When range drops to ~30 miles, find the cheapest station within 75 miles.
3. Refill completely at each stop until the destination is reachable.

External APIs per request: 2 geocoding calls (run in parallel) + 1 routing call.
