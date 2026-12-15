output "namespace" {
  description = "Namespace of the release."
  value       = kubernetes_namespace.this.metadata[0].name
}

output "release_status" {
  description = "Helm release status after the apply."
  value       = helm_release.aether_vault.status
}

output "api_service" {
  description = "In-cluster API address (port-forward it, or use the ingress)."
  value       = "http://${var.release_name}.${var.namespace}.svc.cluster.local:8000"
}
