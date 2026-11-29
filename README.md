# 🧭 WanderPlan — Interactive Multi-Agent Travel Itinerary Planner

An interactive, production-oriented **Concierge Agent** built with the **Google Agent Development Kit (ADK — Python)**, **Google Maps Grounding MCP Server**, **Google Search Grounding**, **Strategic Gemini Model Routing** (**Gemini 4 Hydrogen** + **Gemini 3.8 Flash**), and a chat-first **Web UI**.

> **Scope Note:** WanderPlan generates verified, day-by-day **tabular travel itineraries** (with one-click PDF export) containing opening hours, open days, distances, transit times, group/dietary notes, and running budget tracking. It intentionally performs **no bookings, reservations, or ticket holds**.

---

## Problem & Solution

### The Problem
Planning a realistic multi-day trip is frustratingly manual and error-prone when travelers have to juggle overlapping constraints simultaneously:
- **Opening days & hours**: Attractions and museums frequently close on specific weekdays (e.g., Mondays/Wednesdays) or have strict last-admission windows.
- **Distances from where you're staying**: A great-looking list of attractions falls apart if stops are scattered across a city, exhausting young kids or seniors.
- **Group pacing & accessibility**: Families with young children, strollers, or senior travelers need relaxed daily limits, flat/elevator-friendly routes, and built-in rest breaks.
- **Dietary & allergy safety**: Finding vegetarian, vegan, halal, kosher, gluten-free, or peanut-safe restaurants *along the actual route* takes hours of cross-checking.
- **Running budget control**: Per-person ticket and meal costs add up quickly across a multi-person group.

### The Solution
**WanderPlan** solves this with an interactive **ADK multi-agent concierge** rather than a single monolithic prompt:
1. A conversational **Coordinator** collects trip criteria (or recalls returning travelers' dietary/mobility preferences from cross-session memory) into a strictly validated Pydantic `TripProfile`.
2. Specialized **Attractions & Routes** and **Dining & Dietary** agents run **in parallel** using the **Google Maps Grounding MCP Server** (guarded by hard cost/rate caps and caching) plus **Google Search Grounding**.
3. A **Gemini 4 Hydrogen (Pro)** Architect optimizes geographic clustering, weekday opening hours, group pace, and budget, while a **Gemini 3.8 Flash** Policy Critic self-evaluates every constraint in a bounded refinement loop.
4. Before finalizing, a **Human-in-the-Loop approval gate** pauses so the traveler can approve or tweak the day-by-day outline—then formats the verified schedule into clean day-by-day tables downloadable as a PDF (`cityname-fromdate-todate.pdf`).

---

## Architecture Overview

```mermaid
flowchart TD
    User((Traveler)) <--> WebUI["WanderPlan Web UI (/planner)\nFriendly Chat · Auto Trip Snapshot · HITL Approval Card · Tabular Itinerary"]
    WebUI <--> Coord["TravelConciergeCoordinator (Gemini 3.8 Flash)\nInteractive intake, PreloadMemoryTool recall, async memory write"]

    subgraph Plugins["Runner-Wide ADK BasePlugins (app/agent.py)"]
        P1["GlobalInstructionPlugin (Constitution)"]
        P2["PiiRedactionPlugin (Cloud DLP + Regex)"]
        P3["SafetyAndPolicyGuardrailPlugin (Session-Poisoning Defense + Model Armor)"]
        P4["MapsCostGuardrailPlugin (Call Caps + Session Cache)"]
        P5["ObservabilityPlugin (Structured JSON + Intent vs. Outcome + OTel)"]
    end

    Coord --> Profile["capture_traveler_trip_profile\nStrict Pydantic TripProfile -> session.state"]
    Coord --> Pipeline["ItineraryPlanningPipeline (SequentialAgent)"]

    subgraph Pipeline
        Par["DestinationResearchParallelAgent (ParallelAgent)"]
        Par --> Attr["AttractionsAndRoutesAgent (Flash)\nMaps MCP + WebGroundingSearchAgent"]
        Par --> Dine["DiningAndDietaryAgent (Flash)\nMaps MCP + WebGroundingSearchAgent"]

        Attr --> Loop
        Dine --> Loop

        subgraph Loop["ItineraryRefinementLoop (LoopAgent, max_iterations=3)"]
            Arch["ItineraryArchitectAgent (Gemini 4 Hydrogen - Pro)\nMulti-constraint spatial-temporal & budget optimizer"]
            Crit["ItineraryPolicyCriticAgent (Gemini 3.8 Flash)\nSelf-eval policy check -> CritiqueVerdict schema"]
            Esc["RefinementEscalationChecker (BaseAgent)\nEscalates out when grade == 'pass'"]
            Arch --> Crit --> Esc
        end

        Loop --> HITL["BlueprintApprovalAgent (Flash)\nsubmit_itinerary_blueprint_for_approval (require_confirmation=True)"]
        HITL --> Fmt["TabularItineraryFormatterAgent (Flash)\nexport_tabular_itinerary_artifact -> Markdown Table + ADK Artifact"]
    end
```

---

## Key Engineering Highlights

- **Multi-Agent Workflow & Tiered Model Selection**
  - Coordinates specialized ADK agents across a `SequentialAgent`, a `ParallelAgent` (researching attractions and dietary-friendly dining concurrently via Google Maps Grounding MCP and an isolated `google_search` agent), and a bounded `LoopAgent` with a custom `BaseAgent` exit checker ([`app/sub_agents/`](app/sub_agents/)).
  - Routes complex spatial-temporal and budget optimization (`ItineraryArchitectAgent`) to **Gemini 4 Hydrogen** (`gemini-4-hydrogen`), while keeping conversational intake, parallel lookups, policy critique, compaction, and formatting fast on **Gemini 3.8 Flash** (`gemini-3.8-flash`) ([`app/config/models.py`](app/config/models.py)).

- **Typed Tool Contracts & Self-Recovering Failures**
  - Every custom tool uses explicit, action-oriented names (`capture_traveler_trip_profile`, `check_attraction_opening_hours_for_date`, `calculate_day_budget_and_schedule_audit`, `submit_itinerary_blueprint_for_approval`, `export_tabular_itinerary_artifact`) with detailed Google-style docstrings ([`app/tools/`](app/tools/)).
  - Strict Pydantic v2 models validate inputs and constrain structured agent outputs ([`app/schemas/travel.py`](app/schemas/travel.py)).
  - Recoverable failures (invalid date ranges, weekday closures, quota limits, malformed JSON) return structured `ToolErrorResponse` payloads with concrete next-step instructions instead of raising unhandled exceptions ([`app/tools/errors.py`](app/tools/errors.py)).

- **Session Persistence, Cross-Session Recall & Context Hygiene**
  - Modular behavioral guidelines live in [`app/prompts/constitution.py`](app/prompts/constitution.py) (enforced globally via `GlobalInstructionPlugin`) and role-specific prompts in [`app/prompts/agents.py`](app/prompts/agents.py).
  - Long conversations stay lean via token-triggered history summarization (`EventsCompactionConfig`) and prompt caching (`ContextCacheConfig`) configured on the ADK `App` ([`app/agent.py`](app/agent.py)).
  - Persists multi-turn state locally in SQLite (`DatabaseSessionService`) and traveler preferences in a local JSON store (`PreloadMemoryTool`), with cloud adapters for `VertexAiSessionService` and `VertexAiMemoryBankService` ([`app/memory/services.py`](app/memory/services.py), [`app/memory/memory_config.py`](app/memory/memory_config.py)).
  - Memory extraction runs in background `asyncio` tasks via `after_agent_callback` so turns never stall on persistence I/O ([`app/memory/async_consolidation.py`](app/memory/async_consolidation.py)).

- **Runtime Guardrails, Cost Caps & Interactive Sign-Off**
  - Runner-wide ADK plugins defend against prompt injection and session poisoning, enforce the no-booking boundary (with optional GCP Model Armor support), and cap + cache Google Maps MCP calls per session and per turn ([`app/plugins/safety_guardrail.py`](app/plugins/safety_guardrail.py), [`app/plugins/maps_cost_guardrail.py`](app/plugins/maps_cost_guardrail.py)).
  - An in-loop `ItineraryPolicyCriticAgent` audits opening hours, dietary safety, group pacing, and budget before anything reaches the user.
  - ADK resumability (`ResumabilityConfig`) plus `require_confirmation=True` pauses execution at the trip outline stage so the traveler can approve or request edits in the Web UI before the final schedule and PDF are generated ([`app/tools/hitl_approval.py`](app/tools/hitl_approval.py)).

- **Telemetry, Privacy & Secret Management**
  - Emits Cloud Logging–ready JSON logs via `structlog` correlated with OpenTelemetry `trace_id`/`span_id` ([`app/observability/logging.py`](app/observability/logging.py), [`app/observability/tracing.py`](app/observability/tracing.py)).
  - `ObservabilityPlugin` records paired pre-execution intent and post-execution outcome events (latency, cache hits, error codes) with parent-child OTel spans across every agent and tool call ([`app/observability/plugin.py`](app/observability/plugin.py)).
  - Active PII scrubbing (`PiiRedactionService` + `PiiRedactionPlugin`) strips emails, phone numbers, card numbers, SSNs, passports, and API keys from logs and persisted memory using Google Cloud DLP in GCP and a local regex fallback ([`app/observability/pii.py`](app/observability/pii.py), [`app/plugins/pii_plugin.py`](app/plugins/pii_plugin.py)).
  - Zero hardcoded credentials: `SecretProvider` resolves the restricted Maps MCP key from GCP Secret Manager in cloud environments with `.env` fallback for local dev ([`app/config/secrets.py`](app/config/secrets.py)).

- **Automated Verification & Cloud Infrastructure**
  - Ships a golden behavioral eval suite (`agents-cli eval run` with deterministic policy checks + HITL-aware LLM judge in [`tests/eval/`](tests/eval/)), fast offline unit tests ([`tests/unit/`](tests/unit/)), Google Cloud Build deployment pipelines ([`.cloudbuild/`](.cloudbuild/)), and a zero-secret GitHub Actions lint/test workflow ([`.github/workflows/ci.yaml`](.github/workflows/ci.yaml)).
  - Modular Terraform in [`deployment/terraform/single-project/`](deployment/terraform/single-project/) provisions Cloud Run, IAM, restricted Maps API keys, Secret Manager, Cloud DLP, Model Armor, and an optional monthly billing budget alert.

---

## Quickstart (Local-First)

### 1. Install Dependencies
```bash
uv sync --extra lint --extra eval
```

### 2. Configure Environment
Copy `.env.example` to `.env` and set either your Vertex AI project (`GOOGLE_CLOUD_PROJECT`) or `GEMINI_API_KEY`:
```bash
cp .env.example .env
```
- For **zero-cost offline/mock Maps testing**, set `MAPS_MCP_MODE=mock`.
- For **live Google Maps Grounding MCP**, set `MAPS_MCP_MODE=live` and provide a restricted key (restricted exclusively to `mapstools.googleapis.com`) via Secret Manager (`maps-mcp-api-key`) or `MAPS_API_KEY` in `.env`.

### 3. Launch the WanderPlan Web UI
```bash
uv run uvicorn app.fast_api_app:app --reload --port 8000
```
Open **[http://localhost:8000/planner](http://localhost:8000/planner)** to chat with the Travel Concierge, approve your Itinerary Blueprint, and inspect/export your day-by-day tabular itinerary.

*(You can also run the built-in ADK developer UI with `agents-cli playground`.)*

### 4. Run Tests, Linting & Evaluations
```bash
# Unit tests (zero secrets required)
uv run pytest tests/unit -v

# Linting
uv run ruff check app tests/unit tests/eval

# Automated behavioral evaluations (requires Gemini/Vertex credentials)
MAPS_MCP_MODE=mock agents-cli eval run --dataset tests/eval/datasets/travel-planner-golden.json
```

---

## GCP Infrastructure & Cost Guardrails
- **Terraform IaC**: [`deployment/terraform/single-project/`](deployment/terraform/single-project/) defines Cloud Run, Agent Identity IAM, restricted Maps MCP API key (`mapstools.googleapis.com`), Secret Manager, Cloud DLP, Model Armor, and an optional `$10/month` Billing Budget alert.
- **CI/CD**: Production builds and deployments use **Google Cloud Build** ([`.cloudbuild/`](.cloudbuild/)) so zero GCP secrets ever leave GCP; GitHub Actions ([`.github/workflows/ci.yaml`](.github/workflows/ci.yaml)) runs strictly secretless linting, secret-hygiene checks, and unit tests.
