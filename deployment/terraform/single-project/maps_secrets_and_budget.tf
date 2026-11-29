# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# -----------------------------------------------------------------------------
# Restricted Google Maps Grounding MCP API Key + Secret Manager Storage
# -----------------------------------------------------------------------------

resource "google_apikeys_key" "maps_mcp_key" {
  project      = var.project_id
  name         = "${var.project_name}-maps-mcp-key"
  display_name = "Maps Grounding MCP Restricted Key"

  restrictions {
    api_targets {
      # Restrict strictly to Google Maps Grounding MCP (least privilege).
      service = "mapstools.googleapis.com"
    }
  }

  depends_on = [resource.google_project_service.services]
}

resource "google_secret_manager_secret" "maps_mcp_api_key" {
  project   = var.project_id
  secret_id = var.maps_api_key_secret_name

  replication {
    auto {}
  }

  depends_on = [resource.google_project_service.services]
}

resource "google_secret_manager_secret_version" "maps_mcp_api_key_latest" {
  secret      = google_secret_manager_secret.maps_mcp_api_key.id
  secret_data = google_apikeys_key.maps_mcp_key.key_string
}

# Least-privilege Secret Manager access for the Cloud Run service account & Agent Identity.
resource "google_secret_manager_secret_iam_member" "app_sa_maps_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.maps_mcp_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_secret_manager_secret_iam_member" "agent_identity_maps_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.maps_mcp_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = local.agent_identity_principal
}

# Cloud DLP user role for managed PII de-identification in logs and memory.
resource "google_project_iam_member" "app_sa_dlp_user" {
  project = var.project_id
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.app_sa.email}"

  depends_on = [resource.google_project_service.services]
}

# -----------------------------------------------------------------------------
# Cost-Protection Billing Budget Alert (Optional: enabled when billing_account_id is set)
# -----------------------------------------------------------------------------

resource "google_billing_budget" "travel_planner_cost_guard" {
  count           = var.billing_account_id != "" ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = "${var.project_name} Monthly Cost Guardrail ($${var.monthly_budget_usd})"

  budget_filter {
    projects = ["projects/${data.google_project.project.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.monthly_budget_usd)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }

  depends_on = [resource.google_project_service.services]
}
