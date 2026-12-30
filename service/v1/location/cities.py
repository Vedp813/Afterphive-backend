import math
import re
from typing import Any, Dict, List, Optional, Tuple

GLOBAL_CITIES: List[Dict[str, Any]] = [
    # India
    {"city": "Bengaluru", "country": "India", "lat": 12.9716, "lng": 77.5946, "aliases": ["bangalore", "blr"], "areas": ["Indiranagar", "Koramangala", "HSR Layout", "Whitefield", "JP Nagar", "Jayanagar", "Malleswaram", "Sadashivanagar", "Cubbon Park"]},
    {"city": "Mumbai", "country": "India", "lat": 19.0760, "lng": 72.8777, "aliases": ["bombay", "navi mumbai", "thane"], "areas": ["Bandra", "Andheri", "Powai", "Juhu", "Lower Parel", "Colaba"]},
    {"city": "Pune", "country": "India", "lat": 18.5204, "lng": 73.8567, "aliases": ["poona"], "areas": ["Koregaon Park", "Baner", "Viman Nagar", "Kothrud", "Hinjewadi"]},
    {"city": "Delhi NCR", "country": "India", "lat": 28.6139, "lng": 77.2090, "aliases": ["delhi", "new delhi", "gurgaon", "gurugram", "noida"], "areas": ["Hauz Khas", "Saket", "Connaught Place", "Cyberhub", "Sector 62", "Vasant Kunj"]},
    {"city": "Hyderabad", "country": "India", "lat": 17.3850, "lng": 78.4867, "aliases": ["hyd", "secunderabad"], "areas": ["Jubilee Hills", "Banjara Hills", "Gachibowli", "HITEC City", "Kondapur"]},
    {"city": "Ahmedabad", "country": "India", "lat": 23.0225, "lng": 72.5714, "aliases": ["amdavad", "gandhinagar"], "areas": ["Navrangpura", "Prahlad Nagar", "Bodakdev", "SG Highway", "Satellite"]},
    {"city": "Chennai", "country": "India", "lat": 13.0827, "lng": 80.2707, "aliases": ["madras"], "areas": ["Adyar", "Anna Nagar", "Besant Nagar", "Velachery", "OMR"]},
    {"city": "Kolkata", "country": "India", "lat": 22.5726, "lng": 88.3639, "aliases": ["calcutta"], "areas": ["Salt Lake", "Ballygunge", "New Town", "Park Street"]},
    {"city": "Chandigarh", "country": "India", "lat": 30.7333, "lng": 76.7794, "aliases": ["mohali", "panchkula"], "areas": ["Sector 17", "Sector 35", "Sukhna Lake"]},
    {"city": "Jaipur", "country": "India", "lat": 26.9124, "lng": 75.7873, "aliases": [], "areas": ["C-Scheme", "Malviya Nagar", "Vaishali Nagar"]},
    {"city": "Kochi", "country": "India", "lat": 9.9312, "lng": 76.2673, "aliases": ["cochin", "ernakulam"], "areas": ["Panampilly Nagar", "Kakkanad", "Fort Kochi"]},
    {"city": "Goa", "country": "India", "lat": 15.4909, "lng": 73.8278, "aliases": ["panaji", "panjim"], "areas": ["Panjim", "Assagao", "Anjuna", "Margao"]},
    {"city": "Surat", "country": "India", "lat": 21.1702, "lng": 72.8311, "aliases": [], "areas": ["Vesu", "Adajan", "Piplod"]},
    {"city": "Vadodara", "country": "India", "lat": 22.3072, "lng": 73.1812, "aliases": ["baroda"], "areas": ["Alkapuri", "Gotri", "Akota"]},
    {"city": "Indore", "country": "India", "lat": 22.7196, "lng": 75.8577, "aliases": [], "areas": ["Vijay Nagar", "Saket Nagar"]},
    {"city": "Coimbatore", "country": "India", "lat": 11.0168, "lng": 76.9558, "aliases": [], "areas": ["RS Puram", "Peelamedu"]},

    # United States & Canada
    {"city": "New York", "country": "USA", "lat": 40.7128, "lng": -74.0060, "aliases": ["nyc", "manhattan", "brooklyn", "jersey city"], "areas": ["Manhattan", "Brooklyn", "Williamsburg", "Astoria", "Jersey City"]},
    {"city": "San Francisco", "country": "USA", "lat": 37.7749, "lng": -122.4194, "aliases": ["sf", "bay area", "san jose", "palo alto", "sunnyvale", "oakland", "berkeley"], "areas": ["Mission", "Marina", "SoMa", "Palo Alto", "San Jose"]},
    {"city": "Seattle", "country": "USA", "lat": 47.6062, "lng": -122.3321, "aliases": ["bellevue", "redmond"], "areas": ["Capitol Hill", "Ballard", "South Lake Union", "Bellevue"]},
    {"city": "Los Angeles", "country": "USA", "lat": 34.0522, "lng": -118.2437, "aliases": ["la", "santa monica", "irvine"], "areas": ["Santa Monica", "Venice", "Silver Lake", "Culver City", "Pasadena"]},
    {"city": "Austin", "country": "USA", "lat": 30.2672, "lng": -97.7431, "aliases": ["atx"], "areas": ["Zilker", "East Austin", "Downtown", "Domain"]},
    {"city": "Chicago", "country": "USA", "lat": 41.8781, "lng": -87.6298, "aliases": [], "areas": ["Lincoln Park", "Wicker Park", "West Loop", "Lakeview"]},
    {"city": "Boston", "country": "USA", "lat": 42.3601, "lng": -71.0589, "aliases": ["cambridge"], "areas": ["Back Bay", "Cambridge", "Somerville", "Seaport"]},
    {"city": "Dallas", "country": "USA", "lat": 32.7767, "lng": -96.7970, "aliases": ["dfw", "plano", "frisco"], "areas": ["Uptown", "Plano", "Frisco"]},
    {"city": "Atlanta", "country": "USA", "lat": 33.7490, "lng": -84.3880, "aliases": ["atl"], "areas": ["Midtown", "BeltLine", "Buckhead"]},
    {"city": "Miami", "country": "USA", "lat": 25.7617, "lng": -80.1918, "aliases": [], "areas": ["Brickell", "Wynwood", "Miami Beach"]},
    {"city": "Denver", "country": "USA", "lat": 39.7392, "lng": -104.9903, "aliases": ["boulder"], "areas": ["RiNo", "LoHi", "Wash Park"]},
    {"city": "Washington DC", "country": "USA", "lat": 38.9072, "lng": -77.0369, "aliases": ["dc", "arlington"], "areas": ["Dupont Circle", "Georgetown", "Arlington"]},
    {"city": "Toronto", "country": "Canada", "lat": 43.6532, "lng": -79.3832, "aliases": ["gta", "mississauga", "brampton", "markham"], "areas": ["Downtown", "Liberty Village", "High Park", "Mississauga", "North York"]},
    {"city": "Vancouver", "country": "Canada", "lat": 49.2827, "lng": -123.1207, "aliases": ["burnaby", "surrey", "richmond"], "areas": ["Kitsilano", "Mount Pleasant", "Yaletown", "Burnaby"]},
    {"city": "Waterloo", "country": "Canada", "lat": 43.4643, "lng": -80.5204, "aliases": ["kitchener", "kw"], "areas": ["Uptown Waterloo", "Kitchener"]},
    {"city": "Montreal", "country": "Canada", "lat": 45.5017, "lng": -73.5673, "aliases": ["mtl"], "areas": ["Plateau", "Mile End", "Griffintown"]},
    {"city": "Calgary", "country": "Canada", "lat": 51.0447, "lng": -114.0719, "aliases": [], "areas": ["Beltline", "Kensington"]},
    {"city": "Ottawa", "country": "Canada", "lat": 45.4215, "lng": -75.6972, "aliases": [], "areas": ["Glebe", "Centretown"]},

    # UK, Europe, Middle East & APAC
    {"city": "London", "country": "UK", "lat": 51.5072, "lng": -0.1276, "aliases": [], "areas": ["Shoreditch", "Clapham", "Islington", "Canary Wharf", "Camden"]},
    {"city": "Manchester", "country": "UK", "lat": 53.4808, "lng": -2.2426, "aliases": [], "areas": ["Northern Quarter", "Ancoats", "Didsbury"]},
    {"city": "Dublin", "country": "Ireland", "lat": 53.3498, "lng": -6.2603, "aliases": [], "areas": ["Grand Canal", "Ranelagh", "Portobello"]},
    {"city": "Berlin", "country": "Germany", "lat": 52.5200, "lng": 13.4050, "aliases": [], "areas": ["Kreuzberg", "Prenzlauer Berg", "Mitte"]},
    {"city": "Amsterdam", "country": "Netherlands", "lat": 52.3676, "lng": 4.9041, "aliases": [], "areas": ["De Pijp", "Jordaan", "Oud-West"]},
    {"city": "Paris", "country": "France", "lat": 48.8566, "lng": 2.3522, "aliases": [], "areas": ["Le Marais", "Canal Saint-Martin", "Bastille"]},
    {"city": "Dubai", "country": "UAE", "lat": 25.2048, "lng": 55.2708, "aliases": [], "areas": ["Dubai Marina", "JLT", "Downtown", "Alserkal"]},
    {"city": "Singapore", "country": "Singapore", "lat": 1.3521, "lng": 103.8198, "aliases": ["sg"], "areas": ["Tiong Bahru", "East Coast", "Marina Bay", "Bishan"]},
    {"city": "Sydney", "country": "Australia", "lat": 33.8688 * -1, "lng": 151.2093, "aliases": [], "areas": ["Surry Hills", "Bondi", "Newtown", "Parramatta"]},
    {"city": "Melbourne", "country": "Australia", "lat": 37.8136 * -1, "lng": 144.9631, "aliases": [], "areas": ["Fitzroy", "St Kilda", "Southbank", "Carlton"]},
    {"city": "Auckland", "country": "New Zealand", "lat": 36.8509 * -1, "lng": 174.7645, "aliases": [], "areas": ["Ponsonby", "Takapuna", "CBD"]},
    {"city": "Tokyo", "country": "Japan", "lat": 35.6762, "lng": 139.6503, "aliases": [], "areas": ["Shibuya", "Meguro", "Yoyogi"]},
]

_CITY_LOOKUP: Dict[str, Dict[str, Any]] = {}
_AREA_CANONICAL_LOOKUP: Dict[str, Tuple[Dict[str, Any], str]] = {}
for _entry in GLOBAL_CITIES:
    _CITY_LOOKUP[_entry["city"].lower()] = _entry
    for _alias in list(_entry.get("aliases", [])) + ["banglore"]:
        if _alias == "banglore" and _entry["city"] != "Bengaluru":
            continue
        _CITY_LOOKUP[_alias.lower()] = _entry
    for _area in _entry.get("areas", []):
        _CITY_LOOKUP[_area.lower()] = _entry
        _AREA_CANONICAL_LOOKUP[_area.lower()] = (_entry, _area)


def extract_base_city(raw_city: str) -> str:
    cleaned = (raw_city or "").strip()
    if not cleaned:
        return ""
    for sep in ("·", ",", "-", "/"):
        if sep in cleaned:
            first = cleaned.split(sep, 1)[0].strip()
            if first:
                return first
    return cleaned


def extract_neighborhood(raw_city: str) -> str:
    cleaned = (raw_city or "").strip()
    if not cleaned:
        return ""
    for sep in ("·", ","):
        if sep in cleaned:
            second = cleaned.split(sep, 1)[1].strip()
            if second:
                return second
    return ""


def resolve_city_entry(raw_city: str) -> Optional[Dict[str, Any]]:
    cleaned = (raw_city or "").strip().lower()
    if not cleaned:
        return None
    if cleaned in _CITY_LOOKUP:
        return _CITY_LOOKUP[cleaned]

    base = extract_base_city(raw_city).lower()
    if base in _CITY_LOOKUP:
        return _CITY_LOOKUP[base]

    # Check tokens inside strings like "Mumbai & Bengaluru Turf Crew" or "HSR & Navrangpura Courts"
    for sep in ("·", ",", "&", "/", "-"):
        cleaned = cleaned.replace(sep, " ")
    words = [w.strip() for w in cleaned.split() if len(w.strip()) >= 2]
    for i in range(len(words) - 1):
        pair = f"{words[i]} {words[i + 1]}"
        if pair in _CITY_LOOKUP:
            return _CITY_LOOKUP[pair]
    for w in words:
        if w in _CITY_LOOKUP:
            return _CITY_LOOKUP[w]
    return None


def normalize_city_display(raw_city: str) -> str:
    """
    Canonicalizes raw city strings ('blr' -> 'Bengaluru', 'banglore · indiranagar' -> 'Bengaluru · Indiranagar')
    so free-text typos never fragment city pools.
    """
    cleaned = re.sub(r"\s+", " ", (raw_city or "").strip())[:64]
    if not cleaned:
        return "Bengaluru"

    lower = cleaned.lower()
    # Direct area input (e.g. "Indiranagar" -> "Bengaluru · Indiranagar")
    if lower in _AREA_CANONICAL_LOOKUP and "·" not in cleaned and "," not in cleaned:
        entry, canonical_area = _AREA_CANONICAL_LOOKUP[lower]
        return f"{entry['city']} · {canonical_area}"

    area_part = extract_neighborhood(cleaned)
    base_part = extract_base_city(cleaned)
    entry = _CITY_LOOKUP.get(base_part.lower()) or resolve_city_entry(base_part)

    if entry:
        canon_city = str(entry["city"])
        if area_part:
            canon_area = next(
                (a for a in entry.get("areas", []) if a.lower() == area_part.lower()),
                area_part.title() if area_part.islower() else area_part,
            )
            if canon_area.lower() != canon_city.lower():
                return f"{canon_city} · {canon_area}"
        return canon_city

    if area_part:
        b_disp = base_part.title() if base_part.islower() else base_part
        a_disp = area_part.title() if area_part.islower() else area_part
        return f"{b_disp} · {a_disp}"
    return cleaned.title() if cleaned.islower() else cleaned


def build_city_geo_fields(raw_city: str) -> Dict[str, Any]:
    """
    Returns MongoDB 2dsphere GeoJSON point + normalized city_base for O(log N) spatial & compound indexing.
    """
    entry = resolve_city_entry(raw_city)
    if entry:
        return {
            "city_base": str(entry["city"]),
            "location": {
                "type": "Point",
                "coordinates": [float(entry["lng"]), float(entry["lat"])],
            },
        }
    return {
        "city_base": extract_base_city(raw_city) or "Nearby",
    }


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def compute_city_proximity(viewer_city: str, target_city: str) -> Tuple[int, float, str]:
    """
    Returns (tier, distance_km, distance_label):
      tier 0 -> Exact same city / metro area
      tier 1 -> Known nearest cities ranked by Haversine distance (km)
      tier 2 -> Unlisted / custom global city
    """
    v_raw = (viewer_city or "").strip()
    t_raw = (target_city or "").strip()
    if not v_raw or not t_raw:
        return (2, 99999.0, "")

    v_base = extract_base_city(v_raw).lower()
    t_base = extract_base_city(t_raw).lower()
    if v_base and t_base and v_base == t_base:
        return (0, 0.0, "In your city")

    v_entry = resolve_city_entry(v_raw)
    t_entry = resolve_city_entry(t_raw)
    if v_entry and t_entry:
        if v_entry["city"].lower() == t_entry["city"].lower():
            return (0, 0.0, "In your city")
        km = haversine_km(
            float(v_entry["lat"]),
            float(v_entry["lng"]),
            float(t_entry["lat"]),
            float(t_entry["lng"]),
        )
        rounded_km = max(10, int(round(km / 10.0) * 10))
        label = f"~{rounded_km} km away" if km <= 2500 else ""
        return (1, round(km, 1), label)

    return (2, 99999.0, "")


def search_cities(query: Optional[str] = None) -> List[Dict[str, Any]]:
    q = (query or "").strip().lower()
    results: List[Dict[str, Any]] = []
    for entry in GLOBAL_CITIES:
        haystack = " ".join(
            [
                entry["city"],
                entry["country"],
                *entry.get("aliases", []),
                *entry.get("areas", []),
            ]
        ).lower()
        if not q or q in haystack:
            results.append(
                {
                    "city": entry["city"],
                    "country": entry["country"],
                    "aliases": entry.get("aliases", []),
                    "areas": entry.get("areas", []),
                }
            )
    return results
