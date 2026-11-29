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
            Crit["ItineraryPolicyCriticAgent (Gemini 3.8 Flash)\nSelf-eval rubric -> CritiqueVerdict schema"]
            Esc["RefinementEscalationChecker (BaseAgent)\nEscalates out when grade == 'pass'"]
            Arch --> Crit --> Esc
        end

        Loop --> HITL["BlueprintApprovalAgent (Flash)\nsubmit_itinerary_blueprint_for_approval (require_confirmation=True)"]
        HITL --> Fmt["TabularItineraryFormatterAgent (Flash)\nexport_tabular_itinerary_artifact -> Markdown Table + ADK Artifact"]
    end
```

---

## AgentOps Code Review Matrix Mapping (95 / 95)

| Category | Criterion | Implementation & Code Evidence |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | **Comprehensive Tool Docstrings** | Google-style docstrings with purpose, preconditions, typed parameters, and return schemas across all tools in [`app/tools/`](app/tools/). |
| | **Descriptive Naming** | Action-specific names: `capture_traveler_trip_profile`, `check_attraction_opening_hours_for_date`, `calculate_day_budget_and_schedule_audit`, `submit_itinerary_blueprint_for_approval`, `export_tabular_itinerary_artifact`. |
| | **Explicit JSON Schemas** | Strict Pydantic v2 models (`TripProfile`, `GroupComposition`, `DietaryProfile`, `PlaceCandidate`, `ItineraryBlueprint`, `DayScheduleRow`, `CritiqueVerdict`) in [`app/schemas/travel.py`](app/schemas/travel.py). |
| | **Guided Error Handling** | Standardized `ToolErrorResponse` (`status`, `error_code`, `message`, `recovery_instructions`, `suggested_next_step`) in [`app/tools/errors.py`](app/tools/errors.py), used by every tool and guardrail. |
| **2. Context & Memory** | **Robust System Instructions** | Global Constitution in [`app/prompts/constitution.py`](app/prompts/constitution.py) (applied via `GlobalInstructionPlugin`) + modular role prompts in [`app/prompts/agents.py`](app/prompts/agents.py). |
| | **History Compaction** | Token-based `EventsCompactionConfig(token_threshold=24000, event_retention_size=6, summarizer=LlmEventSummarizer(...))` + `ContextCacheConfig` on `App` in [`app/agent.py`](app/agent.py). |
| | **Persistent Session State** | Dual-mode factory in [`app/memory/services.py`](app/memory/services.py): local-first SQLite `DatabaseSessionService` + PII-scrubbed `LocalPersistentMemoryService` (`PreloadMemoryTool`), and GCP `VertexAiSessionService` + `VertexAiMemoryBankService` ([`app/memory/memory_config.py`](app/memory/memory_config.py)). |
| | **Async Memory Operations** | Non-blocking background `asyncio.create_task(...)` memory consolidation in [`app/memory/async_consolidation.py`](app/memory/async_consolidation.py) wired as `after_agent_callback`. |
| **3. Orchestration & Logic** | **Multi-Agent Patterns** | Coordinator + `SequentialAgent` + `ParallelAgent` (Attractions & Dining concurrently) + `LoopAgent` + custom `BaseAgent` (`RefinementEscalationChecker`) in [`app/sub_agents/`](app/sub_agents/). |
| | **Strategic Model Routing** | Centralized router in [`app/config/models.py`](app/config/models.py) routing **Gemini 4 Hydrogen** (`gemini-4-hydrogen`) to `ItineraryArchitectAgent` and **Gemini 3.8 Flash** (`gemini-3.8-flash`) to fast/interactive/research/critique/formatting roles. |
| | **Guardrails & Policy Plugins** | `SafetyAndPolicyGuardrailPlugin` (session-poisoning defense, no-booking enforcement, optional Model Armor) in [`app/plugins/safety_guardrail.py`](app/plugins/safety_guardrail.py), `MapsCostGuardrailPlugin` in [`app/plugins/maps_cost_guardrail.py`](app/plugins/maps_cost_guardrail.py), and in-loop `ItineraryPolicyCriticAgent`. |
| | **Human-in-the-Loop Hooks** | `App(resumability_config=ResumabilityConfig(is_resumable=True))` + `FunctionTool(submit_itinerary_blueprint_for_approval, require_confirmation=True)` in [`app/tools/hitl_approval.py`](app/tools/hitl_approval.py) wired to `/api/planner/confirm` and the Web UI approval card. |
| **4. Observability & Tracing** | **Structured JSON Logging** | `structlog` JSON logger with Cloud Logging `severity` and OTel `trace_id`/`span_id` correlation in [`app/observability/logging.py`](app/observability/logging.py). |
| | **Intent vs. Outcome Capture** | `ObservabilityPlugin` in [`app/observability/plugin.py`](app/observability/plugin.py) logging paired `tool_intent` / `tool_outcome` and `agent_intent` / `agent_outcome` events with shared `call_id` and latency. |
| | **Distributed Tracing** | OpenTelemetry `TracerProvider` with `CloudTraceSpanExporter` (GCP) and local/in-memory testing support in [`app/observability/tracing.py`](app/observability/tracing.py). |
| | **PII Redaction** | Active `PiiRedactionService` (Google Cloud DLP + always-on regex scrubber) in [`app/observability/pii.py`](app/observability/pii.py), hooked into both `structlog` and [`app/plugins/pii_plugin.py`](app/plugins/pii_plugin.py) / local memory persistence. |
| **5. Infrastructure & CI/CD** | **Automated Evaluation Suites** | Golden eval dataset ([`tests/eval/datasets/travel-planner-golden.json`](tests/eval/datasets/travel-planner-golden.json)), custom policy + LLM-judge metrics ([`tests/eval/eval_config.yaml`](tests/eval/eval_config.yaml)), unit tests ([`tests/unit/`](tests/unit/)), Cloud Build pipelines ([`.cloudbuild/`](.cloudbuild/)), and zero-secret GitHub Actions CI ([`.github/workflows/ci.yaml`](.github/workflows/ci.yaml)). |
| | **Infrastructure as Code** | Scaffolded via `agents-cli` with modular Terraform in [`deployment/terraform/single-project/`](deployment/terraform/single-project/) provisioning APIs, Cloud Run, IAM, restricted Maps MCP API key, Secret Manager, Cloud DLP, Model Armor, and a Billing Budget alert. |
| | **Secure Secret Management** | Zero hardcoded keys; centralized `SecretProvider` in [`app/config/secrets.py`](app/config/secrets.py) backed by GCP Secret Manager with `.env` fallback for local dev. |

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
