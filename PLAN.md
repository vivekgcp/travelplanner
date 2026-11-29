# Travel Itinerary Planner — Implementation Plan (`PLAN.md`)

> **Category:** Travel Concierge Multi-Agent System  
> **Framework:** Google Agent Development Kit (ADK — Python) + `agents-cli`  
> **Models:** **Gemini 4 Hydrogen** (Pro — complex multi-constraint itinerary planning) & **Gemini 3.8 Flash** (`gemini-3.8-flash` — intake, parallel research, self-eval critique, compaction, formatting)  
> **Data Sources:** Google Maps Grounding MCP Server (`https://mapstools.googleapis.com/mcp`, lowest-cost/free-tier guarded) + Google Search Grounding (`google_search`)  
> **UI & Execution Mode:** Lightweight, modern **Web UI** (served via ADK FastAPI) for trip input, HITL blueprint approval, and tabular itinerary display; local-first runnable (Web UI / `agents-cli playground` + SQLite) with full GCP IaC (Terraform) for Cloud Run / Agent Runtime, Vertex AI Memory Bank, Secret Manager, Cloud Trace, and Cloud DLP

---

## 1. Problem Statement & Product Scope

Planning a multi-day trip that simultaneously satisfies **budget limits**, **group demographics** (kids' energy levels, seniors' mobility/rest needs), **attraction opening hours & open days for specific travel dates**, **realistic travel distances from where the group is staying**, and **dietary preferences/allergies** is tedious and error-prone.

### Core Capabilities
1. **Interactive Multi-Turn Discovery**: Proactively gathers and validates:
   - Destination city/region & **where they are staying** (hotel/neighborhood anchor for daily distances)
   - **Travel dates & duration** (mapped to exact days of the week to check opening hours & closures)
   - **Budget** (total or per-day + currency)
   - **Group composition** (adults, kids + ages, seniors, mobility/stroller/accessibility needs)
   - **Interests & place types** (museums, parks, cultural landmarks, scenic spots, interactive/kid-friendly venues)
   - **Dietary preferences & restrictions** (vegetarian, vegan, halal, kosher, gluten-free, allergies, kid-friendly menus)
2. **Parallel Grounded Research**:
   - **Attractions & Routes Specialist** uses **Google Maps Grounding MCP** (`McpToolset`) + a dedicated **Google Search Grounding** sub-agent to verify opening hours, closed days, typical visit duration, ticket cost estimates, and pairwise distances/travel times from the stay location.
   - **Dining & Dietary Specialist** runs concurrently (`ParallelAgent`) to find breakfast/lunch/dinner spots near the day's attractions that match dietary preferences and budget.
3. **Constraint-Aware Scheduling & Self-Evaluation**:
   - Clusters attractions geographically to minimize transit fatigue (especially for kids/seniors), verifies every stop is open on its scheduled day/time, and checks running spend against budget.
   - Runs an automated **Self-Eval Critic** (`LoopAgent`) before presenting the plan.
4. **Human-in-the-Loop (HITL) Blueprint Approval**:
   - Pauses execution with an explicit confirmation hook to present the **high-level Itinerary Blueprint** (proposed daily clusters, meal spots, pacing, and estimated total cost vs. budget).
   - Allows the user to approve or request swaps before generating the final schedule.
5. **Final Tabular Output (No Bookings)**:
   - Produces a clean, structured **day-by-day Markdown & HTML table** containing: Time Slot, Place/Restaurant, Category, Opening Hours & Open Days, Distance & Travel Time from previous stop / stay location, Estimated Cost & Remaining Budget, and Group/Dietary Fit Notes.
   - **Explicitly out of scope:** No booking, reservation, payment, or ticket-hold actions.
6. **Clean Interactive Web UI (`ui/`)**:
   - Served directly from the same FastAPI app as the ADK agent (single process locally and in Cloud Run, zero extra runtime overhead) while keeping `agents-cli playground` working for dev debugging.
   - **Input Panel**: Structured form for destination, stay location, dates, budget, group composition (adults, kids + ages, seniors, mobility), interests, and dietary preferences, paired with a conversational chat box for iterative refinement.
   - **HITL Approval Card**: Dedicated Approve / Request Changes banner whenever the agent pauses at the Itinerary Blueprint gate.
   - **Itinerary View**: Clean, responsive day-by-day tabular layout with a budget summary bar, distance/timing pills, dietary/accessibility badges, and one-click Markdown export.

---

## 2. Multi-Agent System Architecture

```mermaid
flowchart TD
    User((Traveler)) <--> WebUI["Web UI (FastAPI + HTML/CSS/JS)\nTrip Intake Form, Chat, HITL Approval Card & Tabular View"]
    WebUI <--> Coord["TravelConciergeCoordinator (LlmAgent - Gemini 3.8 Flash)\nInteractive intake, memory recall, delegation"]

    subgraph Plugins["Runner-Wide ADK BasePlugins (App-level)"]
        P1["SafetyAndPolicyGuardrailPlugin\nPrompt injection / safety / no-booking policy"]
        P2["MapsCostGuardrailPlugin\nPer-session call cap + response cache"]
        P3["ObservabilityPlugin\nStructured JSON + Intent vs. Outcome + OTel"]
        P4["PiiRedactionPlugin\nCloud DLP + local regex scrubber"]
    end

    Coord --> Intake["capture_traveler_trip_profile (FunctionTool)\nValidates Pydantic TripProfile -> session.state"]
    Coord --> Pipeline["ItineraryPlanningPipeline (SequentialAgent)"]

    subgraph Pipeline
        direction TB
        Par["DestinationResearchParallelAgent (ParallelAgent)"]
        Par --> Attr["AttractionsAndRoutesAgent (Gemini 3.8 Flash)\nMaps MCP Toolset + SearchSubAgent (AgentTool)"]
        Par --> Dine["DiningAndDietaryAgent (Gemini 3.8 Flash)\nMaps MCP Toolset + SearchSubAgent (AgentTool)"]

        Attr --> Loop
        Dine --> Loop

        subgraph Loop["ItineraryRefinementLoop (LoopAgent, max_iterations=3)"]
            Arch["ItineraryArchitectAgent (Gemini 4 Hydrogen - Pro)\nSpatial-temporal & budget optimizer"]
            Crit["ItineraryPolicyCriticAgent (Gemini 3.8 Flash)\nSelf-eval policy check -> CritiqueVerdict schema"]
            Esc["RefinementEscalationChecker (BaseAgent)\nStops loop when verdict == 'pass'"]
            Arch --> Crit --> Esc
        end

        Loop --> HITL["BlueprintApprovalAgent (Gemini 3.8 Flash)\nCalls submit_itinerary_blueprint_for_approval\n(require_confirmation=True -> HITL PAUSE)"]
        HITL --> Fmt["TabularItineraryFormatterAgent (Gemini 3.8 Flash)\nRenders verified day-by-day tabular itinerary\n+ saves ADK Artifact"]
    end

    Coord -. "Async background task\n(after_agent_callback)" .-> Mem["Memory Service\nLocal JSON/SQLite or Vertex AI Memory Bank"]
    Coord <--> Sess["Session Service\nLocal DatabaseSessionService (SQLite)\nor VertexAiSessionService (GCP)"]
```

### Key ADK Architectural Decisions
- **Dedicated `google_search` Sub-Agent (`WebGroundingSearchAgent`)**: In ADK, `google_search` is model-internal grounding and cannot be mixed with custom `FunctionTool`s on the same `LlmAgent` without disabling Automatic Function Calling (AFC). Isolating `google_search` inside a dedicated `WebGroundingSearchAgent` wrapped via `AgentTool` lets both research specialists combine **Google Maps MCP** + **Google Search** cleanly.
- **Factory Functions for Sub-Agents**: All sub-agents are instantiated via factory functions (e.g., `create_attractions_agent()`) to avoid ADK parent-ownership errors and support clean unit/eval instantiation.
- **`App(name="app", ...)` Alignment**: The `App` name matches the agent directory basename (`app/`) as required by `agents-cli eval`.

---

## 3. Google Maps MCP & Lowest-Cost Guardrail Strategy

The planner connects to Google's managed **Maps Grounding MCP Server** (`https://mapstools.googleapis.com/mcp`) using ADK's `McpToolset` and `StreamableHTTPConnectionParams`, with four layers of cost protection to stay comfortably within the free monthly allowance (10,000 Essentials / 5,000 Pro calls/month):

1. **Restricted API Key via Secret Manager**: Key restricted exclusively to `mapstools.googleapis.com`, never hardcoded, retrieved via `SecretProvider` (GCP Secret Manager in prod, `.env` in local dev).
2. **In-Code Circuit Breaker (`MapsCostGuardrailPlugin`)**:
   - Hard cap of **12 Maps MCP calls per session** and **4 calls per turn** (configurable via env).
   - When the cap is reached, `before_tool_callback` short-circuits the call and returns a **Guided Error Response** instructing the agent to synthesize from already-fetched results or fall back to cached data—preventing runaway LLM loops.
3. **In-Session Tool Response Cache**: Deduplicates identical Maps MCP queries (e.g., repeated geocoding of the stay hotel or distance checks) in `session.state["temp:maps_cache"]`.
4. **GCP Console Quotas & Billing Alerts (Provisioned/Documented in Terraform)**:
   - Daily quota ceiling of **100–200 requests/day** on `mapstools.googleapis.com`.
   - GCP Billing Budget Alert at **$5 / $10** threshold via Terraform (`google_billing_budget`).
5. **Offline / CI Deterministic Mock Mode**: A `MAPS_MCP_MODE=mock` toggle provides a deterministic local fixture adapter so GitHub Actions CI and `agents-cli eval` can run repeatable regression tests with **zero API cost**.

---

## 4. Core Design Components

- **Tooling & Data Contracts (`app/tools/`, `app/schemas/travel.py`)**
  - Uses explicit, self-documenting tool names (`capture_traveler_trip_profile`, `check_attraction_opening_hours_for_date`, `calculate_day_budget_and_schedule_audit`, `submit_itinerary_blueprint_for_approval`, `export_tabular_itinerary_artifact`) backed by thorough Google-style docstrings.
  - Enforces strict Pydantic v2 models (`TripProfile`, `GroupComposition`, `DietaryProfile`, `PlaceCandidate`, `ItineraryBlueprint`, `DayScheduleRow`, `CritiqueVerdict`) for argument validation and structured outputs.
  - Standardizes error recovery via `ToolErrorResponse` (`app/tools/errors.py`) so invalid dates, closed weekdays, quota caps, or malformed JSON return clear next-step instructions to the model instead of crashing.

- **Prompting, Context Efficiency & Memory (`app/prompts/`, `app/memory/`, `app/agent.py`)**
  - Separates global behavioral rules (`constitution.py`, attached via `GlobalInstructionPlugin`) from focused role prompts (`agents.py`) with dynamic `{trip_profile?}` state injection.
  - Prevents context bloat in long sessions using ADK's token-based `EventsCompactionConfig` (`LlmEventSummarizer` on Flash) alongside `ContextCacheConfig`.
  - Runs local-first with persistent SQLite sessions (`DatabaseSessionService`) and a PII-scrubbed JSON preference store (`PreloadMemoryTool`), switching cleanly to `VertexAiSessionService` and `VertexAiMemoryBankService` in GCP.
  - Offloads memory consolidation to non-blocking background `asyncio` tasks via `after_agent_callback` (`app/memory/async_consolidation.py`).

- **Agent Orchestration, Model Selection & Interactive Sign-Off (`app/sub_agents/`, `app/config/models.py`, `app/plugins/`)**
  - Composes a Coordinator, `SequentialAgent`, `ParallelAgent` (concurrent Attractions + Dining research), and a bounded `LoopAgent` with a custom `BaseAgent` escalation checker.
  - Routes complex multi-constraint itinerary optimization (`ItineraryArchitectAgent`) to **Gemini 4 Hydrogen** (`gemini-4-hydrogen`) and fast interactive, search, critique, summarization, and formatting roles to **Gemini 3.8 Flash** (`gemini-3.8-flash`).
  - Layers runner-wide plugins (`SafetyAndPolicyGuardrailPlugin` with session-poisoning defense, no-booking enforcement, and optional Model Armor; `MapsCostGuardrailPlugin` with session/turn caps and response caching) with an in-loop `ItineraryPolicyCriticAgent`.
  - Uses `ResumabilityConfig(is_resumable=True)` and `require_confirmation=True` on `submit_itinerary_blueprint_for_approval` so the traveler reviews and approves (or edits) the trip outline before tabular/PDF generation.

- **Observability, Privacy & Secret Handling (`app/observability/`, `app/config/secrets.py`)**
  - Formats all runtime logs as Cloud Logging–compatible JSON via `structlog`, automatically enriched with OpenTelemetry `trace_id` and `span_id`.
  - Tracks paired pre-call intent and post-call outcome events (`ObservabilityPlugin`) linked by `call_id` and parent-child OpenTelemetry spans (`CloudTraceSpanExporter` in GCP, in-memory/local exporter in dev).
  - Actively scrubs sensitive PII across logs, user messages, tool results, and persisted memory via `PiiRedactionService` (Google Cloud DLP when enabled + always-on regex defense-in-depth).
  - Retrieves runtime keys through `SecretProvider` (GCP Secret Manager in cloud mode, gitignored `.env` locally) with zero hardcoded secrets.

- **Testing, Evals & Cloud Provisioning (`tests/`, `deployment/terraform/`, `.cloudbuild/`, `.github/workflows/`)**
  - Combines offline `pytest` unit tests (with `tests/unit/conftest.py` forcing mock mode) with a golden `agents-cli eval` dataset and custom deterministic + HITL-aware LLM-judge metrics.
  - Provisions Cloud Run, IAM, restricted Maps API keys, Secret Manager, Cloud DLP, Model Armor, and an optional monthly billing budget alert via modular Terraform (`deployment/terraform/single-project/`), backed by Google Cloud Build for GCP deploys and a zero-secret GitHub Actions workflow for PR lint/tests.

---

## 5. Proposed Repository Layout

```text
travel-planner/
├── app/                                  # ADK Agent package (matches App(name="app"))
│   ├── __init__.py
│   ├── agent.py                          # root_agent + App (compaction, caching, plugins, resumability)
│   ├── server.py                         # FastAPI server combining ADK Runner API + Web UI routes
│   ├── config/
│   │   ├── models.py                     # Strategic routing: Gemini 3.8 Flash vs. Gemini 4 Hydrogen (Pro)
│   │   ├── secrets.py                    # Secret Manager + local .env SecretProvider
│   │   └── settings.py                   # Typed Pydantic Settings (local vs. GCP mode, Maps caps)
│   ├── schemas/
│   │   └── travel.py                     # Strict Pydantic v2 I/O & domain schemas
│   ├── prompts/
│   │   ├── constitution.py               # Global constitution & safety rules
│   │   ├── coordinator.py                # Intake & dialogue instructions
│   │   ├── researchers.py                # Attractions & Dining specialist instructions
│   │   ├── architect.py                  # Pro-model scheduling & budget instructions
│   │   └── agents.py                     # Role prompts & self-eval policy instructions
│   ├── sub_agents/
│   │   ├── web_search.py                 # Dedicated google_search grounding AgentTool
│   │   ├── attractions_researcher.py     # Maps MCP + Web Search (attractions, hours, routes)
│   │   ├── dining_researcher.py          # Maps MCP + Web Search (dietary-matched restaurants)
│   │   ├── itinerary_architect.py        # Pro-model day-by-day optimizer
│   │   ├── policy_critic.py              # Self-eval critic (structured CritiqueVerdict)
│   │   ├── escalation_checker.py         # Custom BaseAgent to exit LoopAgent
│   │   ├── blueprint_approver.py         # HITL blueprint approval gate agent
│   │   └── tabular_formatter.py          # Final Markdown table + ADK Artifact writer
│   ├── tools/
│   │   ├── maps_mcp.py                   # Google Maps Grounding MCPToolset + mock fallback
│   │   ├── trip_profile.py               # capture_traveler_trip_profile
│   │   ├── schedule_audit.py             # calculate_day_budget_and_schedule_audit, check_opening_hours
│   │   ├── hitl_approval.py              # submit_itinerary_blueprint_for_approval (require_confirmation)
│   │   ├── itinerary_export.py           # export_tabular_itinerary_artifact
│   │   └── errors.py                     # Guided Error Handling helpers (ToolErrorResponse)
│   ├── plugins/
│   │   ├── safety_guardrail.py           # SafetyAndPolicyGuardrailPlugin (+ optional Model Armor)
│   │   ├── maps_cost_guardrail.py        # MapsCostGuardrailPlugin (rate cap + session cache)
│   │   └── pii_plugin.py                 # PiiRedactionPlugin for events/memory
│   ├── memory/
│   │   ├── services.py                   # Dual-mode Session & Memory service factory (SQLite / Vertex AI)
│   │   └── async_consolidation.py        # Non-blocking background memory extraction callback
│   └── observability/
│       ├── logging.py                    # Structured JSON logging (structlog)
│       ├── pii.py                        # Cloud DLP + regex PII scrubber
│       ├── tracing.py                    # OpenTelemetry setup (Cloud Trace / OTLP / Console)
│       └── plugin.py                     # ObservabilityPlugin (Intent vs. Outcome capture)
├── ui/                                   # Lightweight Web UI served by app/server.py
│   ├── index.html                        # Trip intake form, chat panel, HITL approval card & tabular itinerary
│   ├── styles.css                        # Clean, responsive styling (cards, badges, budget bar, tables)
│   └── app.js                            # Session management, streaming/polling API calls, HITL actions & export
├── infra/
│   └── terraform/                        # GCP IaC (APIs, Maps key, Secret Manager, IAM, Cloud Run, Budget)
├── tests/
│   ├── unit/                             # Schema, PII, cost guardrail, error handling, budget tests
│   └── eval/
│       ├── eval_config.yaml              # agents-cli eval metrics & pass thresholds
│       └── datasets/                     # Golden eval cases (family w/ kids, seniors, vegan/halal, tight budget)
├── .github/
│   └── workflows/
│       └── ci.yaml                       # Lint (ruff), unit tests, secret check, mock evals
├── .env.example                          # Template for local dev env vars (no real keys)
├── pyproject.toml                        # Managed with uv (google-adk[gcp,otel-gcp,mcp], structlog, etc.)
├── PLAN.md                               # This plan
└── README.md                             # Problem, architecture diagram, setup & documentation
```

---

## 6. Phased Implementation Roadmap

1. **Phase 1 — Study ADK Reference Recipes & Scaffold**
   - Review `adk-recipes` (`safety-plugins`, `cross-session-memory`, `deep-search`) for canonical patterns.
   - Scaffold the root repository with `agents-cli scaffold create` (or `enhance`) and configure `uv` dependencies (`google-adk`, `mcp`, `structlog`, `pydantic`, `opentelemetry-sdk`, `google-cloud-secret-manager`, `google-cloud-dlp`, `aiosqlite`).
2. **Phase 2 — Core Schemas, Secrets, Observability & Guardrail Plugins**
   - Implement Pydantic v2 schemas (`app/schemas/travel.py`), `SecretProvider`, `PiiRedactionService`, structured JSON logging, OpenTelemetry tracing, `ObservabilityPlugin` (Intent vs. Outcome), `SafetyAndPolicyGuardrailPlugin`, and `MapsCostGuardrailPlugin`.
3. **Phase 3 — Tools, Maps MCP Integration & Persistent/Async Memory**
   - Wire Google Maps Grounding MCP (`McpToolset` + `StreamableHTTPConnectionParams`) with mock fallback for CI.
   - Implement custom tools with comprehensive docstrings, explicit schemas, and guided error handling, including the HITL `submit_itinerary_blueprint_for_approval` tool.
   - Implement dual-mode persistent session/memory services + async background memory consolidation + `EventsCompactionConfig` & `ContextCacheConfig`.
4. **Phase 4 — Multi-Agent Orchestration, Strategic Model Routing & Web UI**
   - Verify exact API model IDs for **Gemini 4 Hydrogen** (Pro) and **Gemini 3.8 Flash** in the configured `GOOGLE_CLOUD_LOCATION`.
   - Build Coordinator, Parallel Research (`AttractionsAndRoutesAgent` + `DiningAndDietaryAgent` + `WebGroundingSearchAgent`), Iterative Refinement `LoopAgent` (Pro Architect + Flash Critic + EscalationChecker), HITL Blueprint Approval, and Tabular Markdown Formatter.
   - Build the lightweight Web UI (`ui/` + `app/server.py`) with the trip intake form, conversational chat, HITL Blueprint Approve/Revise card, and responsive day-by-day tabular itinerary display with Markdown export.
   - Smoke-test locally with `agents-cli run`, `agents-cli playground`, and the Web UI.
5. **Phase 5 — Automated Evaluation Suite, Unit Tests & CI/CD**
   - Write `pytest` unit tests for all deterministic components.
   - Author golden evaluation datasets (`tests/eval/datasets/`) covering diverse traveler personas (kids, seniors, strict dietary needs, closed-day edge cases, budget limits) and run `agents-cli eval run` until all thresholds pass.
   - Add GitHub Actions CI workflow (`.github/workflows/ci.yaml`).
6. **Phase 6 — Terraform IaC, Documentation & Public Repository Polish**
   - Finalize `deployment/terraform/single-project/` and comprehensive `README.md` documenting architecture, setup, and engineering capabilities.

---

## 7. Security & Public Repository Checklist

Before pushing to a **public** GitHub repository:
- [ ] **No internal URLs or references**: Ensure zero internal URLs, corporate references, or private working notes are included in the public repository.
- [ ] **No hardcoded secrets**: Verify `.env` is gitignored, only `.env.example` with placeholder values is committed, and all runtime keys flow through `SecretProvider` / Secret Manager.
- [ ] **Root-level Git repo**: Ensure `pyproject.toml`, `app/`, `infra/`, `tests/`, and `README.md` live at the repository root (not nested in a subfolder).
- [ ] **Strictly synthetic demo data**: Ensure all eval datasets, fixtures, and README examples use synthetic traveler personas and public/mock data only.
