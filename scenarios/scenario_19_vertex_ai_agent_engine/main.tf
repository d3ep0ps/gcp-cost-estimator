provider "google" {
  project = "my-project-id"
  region  = "europe-west4"
}

resource "google_vertex_ai_reasoning_engine" "support_agent" {
  display_name = "customer-support-agent"
  description  = "ADK agent deployed on Vertex AI Agent Engine in europe-west4"
  region       = "europe-west4"

  spec {
    agent_framework = "google-adk"

    deployment_spec {
      min_instances         = 1
      max_instances         = 4
      container_concurrency = 10
      resource_limits = {
        cpu    = "1"
        memory = "4Gi"
      }
    }
  }
}
