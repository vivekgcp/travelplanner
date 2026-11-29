# Travel Itinerary Planner — Implementation Plan (`PLAN.md`)

> **Track:** Concierge Agents (AI in 5 Days Assessment)  
> **Target Score:** **95 / 95** across all 5 categories of the AgentOps Code Review Matrix in [`GUIDELINES.md`](./GUIDELINES.md)  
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
            Crit["ItineraryPolicyCriticAgent (Gemini 3.8 Flash)\nSelf-eval rubric -> CritiqueVerdict schema"]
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

## 4. Rubric Coverage Matrix (95 / 95 Points)

Every criterion from `GUIDELINES.md` maps directly to concrete code modules and verifiable evidence.

### Category 1: Tool & Interface Design (20 / 20 pts)

| Criteria | Pts | Implementation Plan & Code Evidence |
| :--- | :-: | :--- |
| **Comprehensive Tool Docstrings** | 5 | Every custom tool in `app/tools/` uses complete Google-style docstrings describing purpose, preconditions, every argument (type, units, valid ranges), return dictionary structure, and possible error codes. (`tool_context` is omitted from docstrings per ADK conventions.) |
| **Descriptive Naming** | 5 | Action- and domain-specific tool names throughout: `capture_traveler_trip_profile`, `calculate_day_budget_and_schedule_audit`, `check_attraction_opening_hours_for_date`, `submit_itinerary_blueprint_for_approval`, `export_tabular_itinerary_artifact`, `recall_traveler_long_term_preferences`. No generic names (`update_data`, `run_tool`). |
| **Explicit JSON Schemas** | 5 | Strict Pydantic v2 models in `app/schemas/travel.py`: `TripProfile`, `GroupComposition` (adults, kids_ages, seniors, mobility_needs), `DietaryProfile`, `PlaceCandidate`, `OpeningWindow`, `RouteLeg`, `ItineraryBlueprint`, `DayScheduleRow`, `CritiqueVerdict`, `ToolErrorResponse`. Used for tool input validation, structured tool outputs, and `output_schema` on `ItineraryPolicyCriticAgent`. |
| **Guided Error Handling** | 5 | All tools catch domain/API/validation exceptions and return a standardized `ToolErrorResponse` JSON (`status: "error"`, `error_code`, `reason`, `recovery_instructions`, `suggested_next_tool`). Examples: end date before start date, zero budget, Maps MCP quota cap hit, attraction closed on target weekday—each tells the LLM exactly how to recover rather than crashing. |

### Category 2: Context & Memory (20 / 20 pts)

| Criteria | Pts | Implementation Plan & Code Evidence |
| :--- | :-: | :--- |
| **Robust System Instructions** | 5 | Modular "Constitution" prompts in `app/prompts/` (`constitution.py`, `coordinator.py`, `researchers.py`, `architect.py`, `critic.py`) + ADK `GlobalInstructionPlugin`. Defines persona, strict rules (verify opening hours for exact weekday, pace for kids/seniors, strict dietary safety, never fabricate bookings/reservations, never invent distances), and dynamic `{trip_profile}` / `{user_preferences}` state injection. |
| **History Compaction** | 5 | Configured natively on ADK `App` in `app/agent.py`: `EventsCompactionConfig(token_threshold=24000, event_retention_size=6, summarizer=LlmEventSummarizer(llm=Gemini(model="gemini-3.8-flash")))` combined with `ContextCacheConfig(min_tokens=2048, ttl_seconds=1800)` so long interactive planning sessions never suffer context bloat while preserving structured `TripProfile` in `session.state`. |
| **Persistent Session State** | 5 | Dual-mode factory in `app/memory/services.py`: **Local-first** uses ADK `DatabaseSessionService(db_url="sqlite+aiosqlite:///./data/sessions.db")` + persistent SQLite/JSON long-term preference store; **GCP mode** connects to `VertexAiSessionService` (or Cloud SQL PostgreSQL) + `VertexAiMemoryBankService` with `PreloadMemoryTool()` so returning travelers' dietary restrictions, mobility needs, and preferred pace persist across sessions. |
| **Async Memory Operations** | 5 | `after_agent_callback` in `app/memory/async_consolidation.py` schedules PII-scrubbed preference extraction and memory consolidation (`add_events_to_memory`) via non-blocking `asyncio.create_task(...)` with structured error handling and task tracking—ensuring zero UI/turn blocking during memory writes. |

### Category 3: Orchestration & Logic (20 / 20 pts)

| Criteria | Pts | Implementation Plan & Code Evidence |
| :--- | :-: | :--- |
| **Multi-Agent Patterns** | 5 | Uses four ADK orchestration patterns together: (1) **Coordinator** (`TravelConciergeCoordinator`) for user dialogue and delegation, (2) **SequentialAgent** (`ItineraryPlanningPipeline`) for ordered stages, (3) **ParallelAgent** (`DestinationResearchParallelAgent`) running Attractions + Dining specialists concurrently, and (4) **LoopAgent** (`ItineraryRefinementLoop`) with a custom `BaseAgent` (`RefinementEscalationChecker`) for iterative quality refinement. |
| **Strategic Model Routing** | 5 | Centralized model router in `app/config/models.py`: routes fast/interactive/tool-heavy tasks (Coordinator, Attractions & Dining Researchers, Web Search, Self-Eval Critic, History Summarizer, Formatter) to **Gemini 3.8 Flash** (`gemini-3.8-flash`), and routes complex multi-constraint spatial-temporal & budget optimization (`ItineraryArchitectAgent`) to **Gemini 4 Hydrogen** (Pro; exact API model ID verified in `GOOGLE_CLOUD_LOCATION` during Phase 1 and configurable via `PRO_MODEL_ID` / `FLASH_MODEL_ID` env vars). |
| **Guardrails & Policy Plugins** | 5 | Three layers: (1) `SafetyAndPolicyGuardrailPlugin(BasePlugin)` inspecting `before_model_callback` / `after_model_callback` for prompt injection, unsafe content, and forbidden booking promises (with optional **GCP Model Armor** integration), (2) `MapsCostGuardrailPlugin(BasePlugin)` enforcing per-session/turn call caps and caching, and (3) `ItineraryPolicyCriticAgent` performing in-loop **self-evaluation** on opening hours, dietary safety, group pace, and budget. |
| **Human-in-the-Loop Hooks** | 5 | Enabled via `App(resumability_config=ResumabilityConfig(is_resumable=True))` and `FunctionTool(submit_itinerary_blueprint_for_approval, require_confirmation=True)` (plus `tool_context.request_confirmation(...)`). Before generating the final tabular itinerary, execution explicitly pauses and presents the proposed **Itinerary Blueprint** (daily attractions, restaurants, pacing summary, estimated total cost vs. budget) for human confirmation or feedback. |

### Category 4: Observability & Tracing (20 / 20 pts)

| Criteria | Pts | Implementation Plan & Code Evidence |
| :--- | :-: | :--- |
| **Structured JSON Logging** | 5 | Configured in `app/observability/logging.py` using `structlog` with JSON renderer emitting GCP Cloud Logging–compatible fields (`severity`, `timestamp`, `trace_id`, `span_id`, `session_id`, `agent_name`, `event_type`, `latency_ms`). Zero raw `print()` statements in application code. |
| **Intent vs. Outcome Capture** | 5 | `ObservabilityPlugin(BasePlugin)` in `app/observability/plugin.py` logs paired structured events sharing a `call_id`: `before_tool_callback` emits `event_type="tool_intent"` (agent, tool, sanitized args, stated intent) and `after_tool_callback` / `on_tool_error_callback` emits `event_type="tool_outcome"` (status, latency_ms, cache_hit, error_code, result summary). Also logs agent delegation intents vs. outcomes. |
| **Distributed Tracing** | 5 | OpenTelemetry instrumentation in `app/observability/tracing.py` (`opentelemetry-sdk` + `opentelemetry-exporter-gcp-trace` in GCP / OTLP or JSON console exporter locally) linking every user request → Coordinator → ParallelAgent → Maps MCP / Search → LoopAgent → HITL pause/resume under a unified trace/span hierarchy. |
| **PII Redaction** | 5 | `PiiRedactionService` in `app/observability/pii.py` hooked into both the `structlog` processor chain AND the memory/persistence pipeline (`PiiRedactionPlugin` + pre-memory-write hook). Uses **Google Cloud DLP** (`projects.content.deidentify`) when `ENABLE_CLOUD_DLP=true` in GCP, with a deterministic local regex scrubber (emails, phone numbers, credit cards, passport/SSN numbers, street addresses) for zero-cost local execution. |

### Category 5: Infrastructure & CI/CD (15 / 15 pts)

| Criteria | Pts | Implementation Plan & Code Evidence |
| :--- | :-: | :--- |
| **Automated Evaluation Suites** | 5 | (1) **Behavioral Evals (`tests/eval/`)**: `eval_config.yaml` + golden datasets (`tests/eval/datasets/`) run via `agents-cli eval run`, covering multi-turn intake, tool trajectories, opening-hour verification, kids/seniors pacing, dietary safety, budget compliance, and HITL blueprint confirmation. (2) **Unit Tests (`tests/unit/`)**: `pytest` suite validating Pydantic schemas, guided error responses, PII redaction, Maps cost circuit-breaker, and budget math. (3) **GitHub Actions CI (`.github/workflows/ci.yaml`)**: runs `ruff`, `pytest`, secret scan, and mock-mode eval checks on every PR/push. |
| **Infrastructure as Code** | 5 | Project scaffolded via **`agents-cli`** (`agents-cli scaffold create` / `enhance`) + modular **Terraform** in `infra/terraform/` (`main.tf`, `variables.tf`, `outputs.tf`, `apis.tf`, `secrets.tf`, `iam.tf`, `cloud_run.tf`, `budget.tf`) provisioning GCP APIs (`mapstools`, `secretmanager`, `dlp`, `cloudtrace`, `aiplatform`, `run`), restricted Maps API key, Secret Manager secrets, least-privilege service accounts, Cloud Run / Agent Runtime deployment, and a billing budget alert. |
| **Secure Secret Management** | 5 | Centralized `app/config/secrets.py` (`SecretProvider`) fetching `MAPS_API_KEY` and `GEMINI_API_KEY` from **Google Cloud Secret Manager** (`google-cloud-secret-manager`) in GCP, with `.env` fallback strictly for local dev. Includes `.env.example`, `.gitignore` rules, and CI secret-scanning verification—zero hardcoded credentials anywhere. |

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
│   │   └── critic.py                     # Self-eval rubric instructions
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
│       ├── eval_config.yaml              # agents-cli eval criteria & pass thresholds
│       └── datasets/                     # Golden eval cases (family w/ kids, seniors, vegan/halal, tight budget)
├── .github/
│   └── workflows/
│       └── ci.yaml                       # Lint (ruff), unit tests, secret check, mock evals
├── .env.example                          # Template for local dev env vars (no real keys)
├── pyproject.toml                        # Managed with uv (google-adk[gcp,otel-gcp,mcp], structlog, etc.)
├── PLAN.md                               # This plan
└── README.md                             # Problem, architecture diagram, setup, demo & rubric map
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
6. **Phase 6 — Terraform IaC, Documentation & Public Submission Polish**
   - Finalize `infra/terraform/` (including `terraform validate` check) and comprehensive `README.md` mapping every rubric criterion to exact file paths for the automated assessor.

---

## 7. Security & Public Submission Checklist (Per `GUIDELINES.md`)

Before pushing to a **public** GitHub repository for the Assessment Agent:
- [ ] **No internal URLs or references**: Ensure zero internal URLs, corporate references, or private working notes are included in the public repository.
- [ ] **No hardcoded secrets**: Verify `.env` is gitignored, only `.env.example` with placeholder values is committed, and all runtime keys flow through `SecretProvider` / Secret Manager.
- [ ] **Root-level Git repo**: Ensure `pyproject.toml`, `app/`, `infra/`, `tests/`, and `README.md` live at the repository root (not nested in a subfolder).
- [ ] **Strictly synthetic demo data**: Ensure all eval datasets, fixtures, and README examples use synthetic traveler personas and public/mock data only.
