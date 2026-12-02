resource "google_vertex_ai_reasoning_engine" "agent" {
  display_name = "support-agent"
  region       = "europe-west4"

  spec {
    agent_framework = "google-adk"

    deployment_spec {
      min_instances = 1
      max_instances = 4
      resource_limits = {
        cpu    = "2"
        memory = "4Gi"
      }
    }
  }
}

resource "google_vertex_ai_reasoning_engine" "minimal_agent" {
  display_name = "minimal-agent"
  region       = "us-central1"
}
