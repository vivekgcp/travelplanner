"""Strict Pydantic v2 input/output schemas for the Travel Itinerary Planner.

These schemas constrain LLM tool calls, enforce domain invariants (dates, budget,
group demographics, dietary safety), and provide typed structured outputs for
self-evaluation and blueprint approval.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator


class GroupComposition(BaseModel):
    """Traveler group breakdown used to tune daily pace and accessibility."""

    adults: int = Field(
        default=2,
        ge=1,
        le=20,
        description="Number of adult travelers (ages 18-64).",
    )
    kids_ages: list[int] = Field(
        default_factory=list,
        description="List of ages for each child traveler (0-17).",
    )
    seniors: int = Field(
        default=0,
        ge=0,
        le=20,
        description="Number of senior travelers (ages 65+).",
    )
    mobility_needs: list[str] = Field(
        default_factory=list,
        description="Accessibility or mobility needs (e.g., 'wheelchair', 'minimal stairs', 'frequent rest breaks').",
    )
    stroller_needed: bool = Field(
        default=False,
        description="Whether the group is traveling with a stroller.",
    )

    @field_validator("kids_ages")
    @classmethod
    def validate_kids_ages(cls, ages: list[int]) -> list[int]:
        for age in ages:
            if age < 0 or age > 17:
                raise ValueError(
                    f"Child age '{age}' is invalid; each child age must be between 0 and 17."
                )
        return ages

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_travelers(self) -> int:
        return self.adults + len(self.kids_ages) + self.seniors

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_kids(self) -> bool:
        return len(self.kids_ages) > 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_seniors(self) -> bool:
        return self.seniors > 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def recommended_pace(self) -> Literal["relaxed", "moderate", "active"]:
        if (
            self.has_seniors
            or self.stroller_needed
            or any(age <= 6 for age in self.kids_ages)
            or bool(self.mobility_needs)
        ):
            return "relaxed"
        if self.has_kids:
            return "moderate"
        return "active"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def recommended_max_attractions_per_day(self) -> int:
        pace = self.recommended_pace
        if pace == "relaxed":
            return 3
        if pace == "moderate":
            return 4
        return 5


class DietaryProfile(BaseModel):
    """Dietary preferences, religious requirements, and allergies."""

    restrictions: list[str] = Field(
        default_factory=list,
        description="Dietary preferences/restrictions (e.g., 'vegetarian', 'vegan', 'halal', 'kosher', 'gluten-free').",
    )
    allergies: list[str] = Field(
        default_factory=list,
        description="Food allergies that must be strictly avoided (e.g., 'peanuts', 'shellfish', 'dairy').",
    )
    kid_friendly_menus_needed: bool = Field(
        default=False,
        description="Whether dining stops should offer kid-friendly menus.",
    )
    notes: str = Field(
        default="",
        description="Additional dining preferences (e.g., 'casual sit-down', 'local street food').",
    )


class TripProfile(BaseModel):
    """Complete validated traveler requirements stored in session state."""

    destination: str = Field(
        min_length=2,
        max_length=120,
        description="Target city or region to visit (e.g., 'Kyoto, Japan' or 'San Diego, CA').",
    )
    stay_location: str = Field(
        min_length=2,
        max_length=200,
        description="Hotel name, neighborhood, or landmark where the group is staying (anchor for daily distances).",
    )
    start_date: date = Field(
        description="First day of the trip in YYYY-MM-DD format.",
    )
    end_date: date = Field(
        description="Last day of the trip in YYYY-MM-DD format (inclusive).",
    )
    total_budget: float = Field(
        gt=0,
        description="Total trip budget for attractions, local transit, and dining (excluding flights/hotel unless stated).",
    )
    currency: str = Field(
        default="USD",
        min_length=3,
        max_length=5,
        description="ISO currency code (e.g., 'USD', 'EUR', 'JPY', 'INR').",
    )
    group: GroupComposition = Field(
        default_factory=GroupComposition,
        description="Traveler group demographics and accessibility requirements.",
    )
    interests: list[str] = Field(
        min_length=1,
        description="Types of places the group wants to visit (e.g., 'museums', 'parks', 'science centers', 'history').",
    )
    dietary: DietaryProfile = Field(
        default_factory=DietaryProfile,
        description="Dietary preferences and food allergies for restaurant recommendations.",
    )

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_date_range(self) -> TripProfile:
        if self.end_date < self.start_date:
            raise ValueError(
                f"end_date ({self.end_date}) cannot be earlier than start_date ({self.start_date})."
            )
        days = (self.end_date - self.start_date).days + 1
        if days > 14:
            raise ValueError(
                f"Trip duration is {days} days, which exceeds the 14-day maximum for detailed daily planning."
            )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_days(self) -> int:
        return (self.end_date - self.start_date).days + 1

    @computed_field  # type: ignore[prop-decorator]
    @property
    def dates_with_weekdays(self) -> list[dict[str, str]]:
        """Return each trip date paired with its day-of-week for opening-hour checks."""
        result: list[dict[str, str]] = []
        for offset in range(self.duration_days):
            current = self.start_date + timedelta(days=offset)
            result.append(
                {
                    "day_number": str(offset + 1),
                    "date": current.isoformat(),
                    "weekday": current.strftime("%A"),
                }
            )
        return result


class PlaceCandidate(BaseModel):
    """Grounded attraction or dining venue candidate returned by research agents."""

    name: str = Field(min_length=1, description="Official name of the place.")
    category: Literal["attraction", "restaurant", "cafe", "park", "museum", "other"] = Field(
        description="Place category."
    )
    address: str = Field(default="", description="Formatted street address or area.")
    open_days: list[str] = Field(
        default_factory=list,
        description="Days of the week the place is open (e.g., ['Tuesday', 'Wednesday', ...]).",
    )
    opening_hours_summary: str = Field(
        default="Verify locally",
        description="Human-readable opening hours (e.g., '09:00-17:00, Closed Mondays').",
    )
    estimated_cost_per_person: float = Field(
        default=0.0,
        ge=0.0,
        description="Estimated ticket or meal cost per person in trip currency.",
    )
    estimated_duration_minutes: int = Field(
        default=90,
        ge=15,
        le=480,
        description="Recommended visit or meal duration in minutes.",
    )
    distance_from_stay_km: float = Field(
        default=0.0,
        ge=0.0,
        description="Approximate distance in kilometers from the user's stay location.",
    )
    travel_time_minutes: int = Field(
        default=15,
        ge=0,
        description="Estimated travel time in minutes from the stay location or previous stop.",
    )
    kid_friendly: bool = Field(default=True, description="Suitable for children.")
    senior_accessible: bool = Field(
        default=True, description="Accessible / comfortable for senior travelers."
    )
    dietary_options: list[str] = Field(
        default_factory=list,
        description="Supported dietary options (for restaurants/cafes).",
    )
    source: str = Field(
        default="google_maps_mcp",
        description="Grounding source ('google_maps_mcp', 'google_search', or 'mock_fixture').",
    )


class BlueprintDaySummary(BaseModel):
    """High-level summary of one day in the proposed Itinerary Blueprint."""

    day_number: int = Field(ge=1, description="1-based day index.")
    date_str: str = Field(description="ISO date string (YYYY-MM-DD).")
    weekday: str = Field(description="Day of the week (e.g., 'Saturday').")
    theme: str = Field(description="Short geographic or thematic label for the day.")
    planned_attractions: list[str] = Field(
        default_factory=list, description="Ordered list of attraction names."
    )
    planned_meals: list[str] = Field(
        default_factory=list, description="Recommended restaurants/cafes along the route."
    )
    estimated_day_cost: float = Field(
        ge=0.0, description="Estimated total group spend for this day."
    )
    max_leg_distance_km: float = Field(
        ge=0.0, description="Longest single transit leg in kilometers for this day."
    )


class ItineraryBlueprint(BaseModel):
    """High-level plan presented to the user at the HITL approval gate."""

    destination: str = Field(description="Trip destination.")
    stay_location: str = Field(description="Base hotel/neighborhood.")
    total_days: int = Field(ge=1, description="Total number of planned days.")
    total_budget: float = Field(gt=0, description="User's total trip budget.")
    estimated_total_cost: float = Field(
        ge=0.0, description="Sum of estimated daily costs across the whole group."
    )
    currency: str = Field(default="USD", description="ISO currency code.")
    pacing_summary: str = Field(
        description="Summary of how the schedule accommodates kids, seniors, and mobility needs."
    )
    dietary_summary: str = Field(
        description="Summary of how meal spots match dietary preferences and allergies."
    )
    days: list[BlueprintDaySummary] = Field(
        min_length=1, description="Ordered daily blueprint summaries."
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_within_budget(self) -> bool:
        return self.estimated_total_cost <= self.total_budget

    @computed_field  # type: ignore[prop-decorator]
    @property
    def budget_remaining(self) -> float:
        return round(self.total_budget - self.estimated_total_cost, 2)


class DayScheduleRow(BaseModel):
    """Single row of the final tabular day-by-day itinerary."""

    day_number: int = Field(ge=1, description="1-based day index.")
    date_str: str = Field(description="Date in YYYY-MM-DD format.")
    weekday: str = Field(description="Day of the week.")
    time_slot: str = Field(description="Scheduled time window (e.g., '09:30 - 11:30').")
    place_name: str = Field(description="Attraction or restaurant name.")
    category: str = Field(description="Category (e.g., 'Museum', 'Park', 'Lunch').")
    opening_hours: str = Field(description="Verified opening hours for that day.")
    open_days: str = Field(description="Days of week the venue is open.")
    distance_from_previous: str = Field(
        description="Distance from previous stop or stay location (e.g., '1.4 km from Hotel')."
    )
    travel_time_minutes: int = Field(
        ge=0, description="Estimated transit time in minutes from previous stop."
    )
    estimated_cost: float = Field(
        ge=0.0, description="Estimated total group cost for this stop."
    )
    running_budget_remaining: float = Field(
        description="Remaining trip budget after this stop."
    )
    group_and_dietary_notes: str = Field(
        default="",
        description="Suitability notes for kids, seniors, mobility, and dietary preferences.",
    )


class CritiqueViolation(BaseModel):
    """A single constraint violation identified by the self-eval Policy Critic."""

    category: Literal[
        "opening_hours",
        "budget",
        "group_pace",
        "dietary_safety",
        "distance_logistics",
        "no_booking_policy",
        "completeness",
    ] = Field(description="Constraint domain violated.")
    severity: Literal["critical", "warning"] = Field(
        description="'critical' triggers a fail verdict; 'warning' is advisory."
    )
    description: str = Field(description="Exact explanation of the issue found.")
    suggested_fix: str = Field(description="Actionable change for the Architect.")


class CritiqueVerdict(BaseModel):
    """Structured self-evaluation output from ItineraryPolicyCriticAgent."""

    grade: Literal["pass", "fail"] = Field(
        description="'pass' if zero critical violations remain; 'fail' otherwise."
    )
    score_out_of_10: int = Field(
        ge=1, le=10, description="Overall quality score from 1 to 10."
    )
    violations: list[CritiqueViolation] = Field(
        default_factory=list,
        description="List of any detected violations (empty when perfect).",
    )
    revision_instructions: str = Field(
        default="",
        description="Concise instructions for the Architect if grade == 'fail'.",
    )
