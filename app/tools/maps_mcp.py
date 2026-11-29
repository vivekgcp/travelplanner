"""Google Maps Grounding MCP toolset with lowest-cost guardrails and mock fallback.

In `live` mode, connects to Google's managed Maps Grounding MCP Server
(`https://mapstools.googleapis.com/mcp`) using ADK's `McpToolset` and
`StreamableHTTPConnectionParams`, authenticating with a restricted API key
retrieved securely from `SecretProvider` (GCP Secret Manager or local `.env`).

In `mock` mode (or when no Maps API key is configured locally), exposes
deterministic local fixture FunctionTools so CI, unit tests, and offline evals
run reproducibly at zero API cost.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import (
    StreamableHTTPConnectionParams,
)

from app.config.secrets import SecretProvider, get_secret_provider
from app.config.settings import AppSettings, get_settings
from app.observability.logging import get_logger
from app.schemas.travel import PlaceCandidate
from app.tools.errors import make_tool_error

# Deterministic synthetic fixture catalog for zero-cost offline dev, CI, and evals.
_MOCK_PLACES_DB: dict[str, list[dict[str, Any]]] = {
    "san diego": [
        {
            "name": "San Diego Zoo",
            "category": "attraction",
            "address": "2920 Zoo Dr, San Diego, CA 92101",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "09:00-17:00 daily",
            "estimated_cost_per_person": 72.0,
            "estimated_duration_minutes": 210,
            "distance_from_stay_km": 3.8,
            "travel_time_minutes": 12,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["vegetarian", "gluten-free", "kid-friendly"],
            "notes": "Guided bus tour and Skyfari aerial tram reduce walking for seniors and kids.",
        },
        {
            "name": "Balboa Park Botanical Building & Lily Pond",
            "category": "park",
            "address": "1549 El Prado, San Diego, CA 92101",
            "open_days": ["Tuesday", "Wednesday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "10:00-16:00 (Closed Mondays & Thursdays)",
            "estimated_cost_per_person": 0.0,
            "estimated_duration_minutes": 75,
            "distance_from_stay_km": 3.4,
            "travel_time_minutes": 10,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": [],
            "notes": "Flat paved paths, abundant shaded benches, stroller- and wheelchair-friendly.",
        },
        {
            "name": "Fleet Science Center",
            "category": "museum",
            "address": "1875 El Prado, San Diego, CA 92101",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "10:00-17:00 daily",
            "estimated_cost_per_person": 25.0,
            "estimated_duration_minutes": 120,
            "distance_from_stay_km": 3.5,
            "travel_time_minutes": 11,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": [],
            "notes": "Hands-on STEM exhibits for kids, elevator access, IMAX theater seating.",
        },
        {
            "name": "USS Midway Museum",
            "category": "museum",
            "address": "910 N Harbor Dr, San Diego, CA 92101",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "10:00-17:00 daily (last admission 16:00)",
            "estimated_cost_per_person": 32.0,
            "estimated_duration_minutes": 150,
            "distance_from_stay_km": 1.8,
            "travel_time_minutes": 8,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": [],
            "notes": "Elevators to flight deck and hangar deck; audio tour includes kid version.",
        },
        {
            "name": "La Jolla Cove & Tide Pools",
            "category": "park",
            "address": "1100 Coast Blvd, La Jolla, CA 92037",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "Open 24 hours (best 08:00-17:00)",
            "estimated_cost_per_person": 0.0,
            "estimated_duration_minutes": 90,
            "distance_from_stay_km": 21.5,
            "travel_time_minutes": 25,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": [],
            "notes": "Paved coastal boardwalk with sea lion viewing; stairs only if descending to beach.",
        },
        {
            "name": "Plant Power Fast Food (Balboa / Ocean Beach)",
            "category": "restaurant",
            "address": "2204 Sunset Cliffs Blvd, San Diego, CA 92107",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "11:00-22:00 daily",
            "estimated_cost_per_person": 16.0,
            "estimated_duration_minutes": 50,
            "distance_from_stay_km": 9.2,
            "travel_time_minutes": 16,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["vegan", "vegetarian", "dairy-free", "peanut-free", "kid-friendly"],
            "notes": "100% plant-based burgers, tenders, and shakes; great for kids.",
        },
        {
            "name": "Cafe Gratitude San Diego (Little Italy)",
            "category": "restaurant",
            "address": "1980 Kettner Blvd, San Diego, CA 92101",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "09:00-21:00 daily",
            "estimated_cost_per_person": 24.0,
            "estimated_duration_minutes": 60,
            "distance_from_stay_km": 2.1,
            "travel_time_minutes": 8,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["vegan", "vegetarian", "gluten-free", "nut-allergy-aware"],
            "notes": "Calm sit-down seating, clear allergen menu, near Waterfront & USS Midway.",
        },
        {
            "name": "Prado Restaurant at Balboa Park",
            "category": "restaurant",
            "address": "1549 El Prado, San Diego, CA 92101",
            "open_days": ["Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "11:30-21:00 (Closed Mondays)",
            "estimated_cost_per_person": 32.0,
            "estimated_duration_minutes": 75,
            "distance_from_stay_km": 3.4,
            "travel_time_minutes": 10,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["vegetarian", "gluten-free", "kid-friendly"],
            "notes": "Steps from Balboa Park museums; shaded patio ideal for seniors.",
        },
    ],
    "kyoto": [
        {
            "name": "Kiyomizu-dera Temple",
            "category": "attraction",
            "address": "1-294 Kiyomizu, Higashiyama Ward, Kyoto",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "06:00-18:00 daily",
            "estimated_cost_per_person": 4.0,
            "estimated_duration_minutes": 120,
            "distance_from_stay_km": 3.2,
            "travel_time_minutes": 15,
            "kid_friendly": True,
            "senior_accessible": False,
            "dietary_options": [],
            "notes": "Steep approach hill; take taxi to upper drop-off if traveling with seniors.",
        },
        {
            "name": "Kyoto Railway Museum",
            "category": "museum",
            "address": "Kankijicho, Shimogyo Ward, Kyoto",
            "open_days": ["Monday", "Tuesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "10:00-17:00 (Closed Wednesdays)",
            "estimated_cost_per_person": 10.0,
            "estimated_duration_minutes": 150,
            "distance_from_stay_km": 1.6,
            "travel_time_minutes": 10,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["kid-friendly"],
            "notes": "Interactive trains, elevators throughout, stroller rentals available.",
        },
        {
            "name": "Mumokuteki Cafe Kyoto",
            "category": "restaurant",
            "address": "351 Iseyacho, Nakagyo Ward, Kyoto",
            "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "opening_hours_summary": "11:30-19:00 daily",
            "estimated_cost_per_person": 15.0,
            "estimated_duration_minutes": 60,
            "distance_from_stay_km": 2.4,
            "travel_time_minutes": 12,
            "kid_friendly": True,
            "senior_accessible": True,
            "dietary_options": ["vegan", "vegetarian", "dairy-free", "halal-friendly"],
            "notes": "100% plant-based Japanese comfort food; allergen cards available.",
        },
    ],
}


def search_places_via_maps_mock(
    destination: str,
    category_query: str,
    dietary_filter: str = "",
) -> dict[str, Any]:
    """Search for attractions or restaurants using deterministic local Maps fixtures.

    Used automatically when `MAPS_MCP_MODE=mock` or when no live Google Maps MCP
    API key is configured. Returns verified opening days, hours, estimated costs,
    distances from the stay area, and kid/senior/dietary suitability.

    Args:
        destination: Target city or region name (e.g., 'San Diego, CA', 'Kyoto').
        category_query: Search keywords or place type (e.g., 'museums', 'parks',
            'vegetarian restaurant', 'zoo').
        dietary_filter: Optional dietary requirement to filter dining venues
            (e.g., 'vegetarian', 'vegan', 'gluten-free', 'halal').

    Returns:
        Dictionary with 'status', 'source', 'destination', and 'places' list,
        or a guided error payload if destination is empty.
    """
    if not destination or len(destination.strip()) < 2:
        return make_tool_error(
            error_code="MISSING_DESTINATION",
            message="Destination cannot be empty when searching places.",
            recovery_instructions="Provide a valid city or region name from the captured TripProfile.",
            suggested_next_step="Call capture_traveler_trip_profile or pass destination explicitly.",
        )

    dest_lower = destination.lower()
    matched_city_places: list[dict[str, Any]] = []
    for city_key, places in _MOCK_PLACES_DB.items():
        if city_key in dest_lower:
            matched_city_places = list(places)
            break

    if not matched_city_places:
        # Generic synthetic fallback so any city works cleanly in mock mode.
        matched_city_places = [
            {
                "name": f"{destination} Central Museum",
                "category": "museum",
                "address": f"100 Main St, {destination}",
                "open_days": ["Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                "opening_hours_summary": "09:30-17:30 (Closed Mondays)",
                "estimated_cost_per_person": 18.0,
                "estimated_duration_minutes": 120,
                "distance_from_stay_km": 2.2,
                "travel_time_minutes": 10,
                "kid_friendly": True,
                "senior_accessible": True,
                "dietary_options": [],
                "notes": "Elevator access and shaded courtyard.",
            },
            {
                "name": f"{destination} Botanical Gardens & Park",
                "category": "park",
                "address": f"250 Park Ave, {destination}",
                "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                "opening_hours_summary": "08:00-18:00 daily",
                "estimated_cost_per_person": 0.0,
                "estimated_duration_minutes": 90,
                "distance_from_stay_km": 3.0,
                "travel_time_minutes": 12,
                "kid_friendly": True,
                "senior_accessible": True,
                "dietary_options": [],
                "notes": "Paved paths suitable for strollers and seniors.",
            },
            {
                "name": f"Green Leaf Kitchen ({destination})",
                "category": "restaurant",
                "address": f"142 Market St, {destination}",
                "open_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                "opening_hours_summary": "11:00-21:00 daily",
                "estimated_cost_per_person": 22.0,
                "estimated_duration_minutes": 60,
                "distance_from_stay_km": 1.9,
                "travel_time_minutes": 9,
                "kid_friendly": True,
                "senior_accessible": True,
                "dietary_options": ["vegetarian", "vegan", "gluten-free", "halal", "kid-friendly"],
                "notes": "Allergen-friendly menu with quiet seating.",
            },
        ]

    q_lower = category_query.lower()
    is_dining = any(
        w in q_lower for w in ("food", "restaurant", "dining", "lunch", "dinner", "cafe", "eat", "vegan", "vegetarian", "halal")
    )
    filtered = [
        p
        for p in matched_city_places
        if (p["category"] in ("restaurant", "cafe") if is_dining else p["category"] not in ("restaurant", "cafe"))
    ]
    if dietary_filter:
        d_lower = dietary_filter.lower()
        diet_matches = [
            p for p in filtered if any(d_lower in opt.lower() for opt in p.get("dietary_options", []))
        ]
        if diet_matches:
            filtered = diet_matches

    selected = filtered or matched_city_places
    validated_places = [
        PlaceCandidate.model_validate({**p, "source": "mock_maps_fixture"}).model_dump(
            mode="json"
        )
        for p in selected
    ]
    return {
        "status": "success",
        "source": "mock_maps_fixture",
        "destination": destination,
        "query": category_query,
        "places": validated_places,
    }


def compute_route_distance_via_maps_mock(
    origin: str,
    destination: str,
    travel_mode: str = "drive",
) -> dict[str, Any]:
    """Compute approximate distance and travel time between two locations using mock fixtures.

    Args:
        origin: Starting address, hotel/stay location, or attraction name.
        destination: Ending attraction or restaurant name/address.
        travel_mode: Transit mode: 'walk', 'transit', or 'drive'.

    Returns:
        Dictionary with 'status', 'origin', 'destination', 'distance_km',
        'travel_time_minutes', and 'travel_mode'.
    """
    if not origin.strip() or not destination.strip():
        return make_tool_error(
            error_code="INVALID_ROUTE_ENDPOINTS",
            message="Both origin and destination are required to compute route distance.",
            recovery_instructions="Pass both the starting point (stay location or previous stop) and destination place name.",
            suggested_next_step="Retry compute_route_distance_via_maps_mock with valid place names.",
        )

    mode = travel_mode.lower().strip()
    if mode not in ("walk", "transit", "drive"):
        return make_tool_error(
            error_code="UNSUPPORTED_TRAVEL_MODE",
            message=f"Unsupported travel_mode '{travel_mode}'.",
            recovery_instructions="Use one of: 'walk', 'transit', or 'drive'.",
            suggested_next_step="Retry with travel_mode='drive' or 'walk'.",
        )

    # Deterministic pseudo-distance in [1.2, 6.5] km based on endpoint names.
    seed = sum(ord(c) for c in (origin.lower() + destination.lower()))
    distance_km = round(1.2 + (seed % 53) / 10.0, 1)
    speed_kmh = {"walk": 4.5, "transit": 18.0, "drive": 30.0}[mode]
    travel_time_minutes = max(5, round((distance_km / speed_kmh) * 60))

    return {
        "status": "success",
        "source": "mock_maps_fixture",
        "origin": origin,
        "destination": destination,
        "travel_mode": mode,
        "distance_km": distance_km,
        "travel_time_minutes": travel_time_minutes,
    }


def build_maps_tools(
    settings: AppSettings | None = None,
    secret_provider: SecretProvider | None = None,
) -> list[Any]:
    """Build either the live Google Maps Grounding MCPToolset or mock fallback tools.

    Live mode requires `MAPS_MCP_MODE=live` and a resolved `MAPS_API_KEY` from
    GCP Secret Manager (or local `.env`). Falls back gracefully to deterministic
    mock tools when `MAPS_MCP_MODE=mock` or when no key is configured.
    """
    cfg = settings or get_settings()
    secrets = secret_provider or get_secret_provider()
    logger = get_logger("maps_mcp")

    if cfg.maps_mcp_mode == "live":
        api_key = secrets.get_maps_api_key(required=False)
        if api_key:
            logger.info(
                "maps_mcp_initialized",
                mode="live",
                endpoint=cfg.maps_mcp_url,
                max_calls_per_session=cfg.maps_max_calls_per_session,
            )
            return [
                McpToolset(
                    connection_params=StreamableHTTPConnectionParams(
                        url=cfg.maps_mcp_url,
                        headers={"X-Goog-Api-Key": api_key},
                    )
                )
            ]
        logger.warning(
            "maps_mcp_key_missing_falling_back_to_mock",
            mode="mock_fallback",
            secret_name=cfg.maps_api_key_secret_name,
        )

    return [search_places_via_maps_mock, compute_route_distance_via_maps_mock]
