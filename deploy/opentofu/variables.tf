variable "kubeconfig_path" {
  description = "Path to the kubeconfig of the target cluster. Any conformant Kubernetes works (EKS, GKE, AKS, k3s, kind)."
  type        = string
  default     = "~/.kube/config"
}

variable "kube_context" {
  description = "kubeconfig context to use; empty means the file's current context."
  type        = string
  default     = ""
}

variable "namespace" {
  description = "Namespace the release is installed into (created when absent)."
  type        = string
  default     = "aether-vault"
}

variable "release_name" {
  description = "Helm release name."
  type        = string
  default     = "aether-vault"
}

variable "chart_path" {
  description = "Path to the chart. Defaults to the chart in this repository."
  type        = string
  default     = "../helm/aether-vault"
}

variable "image_tag" {
  description = "aether-vault-engine image tag; empty keeps the chart's own pinned default."
  type        = string
  default     = ""
}

variable "replica_count" {
  description = "API replicas. Two or more is the HA topology the weekly kind drill exercises."
  type        = number
  default     = 2

  validation {
    condition     = var.replica_count >= 1
    error_message = "replica_count must be at least 1."
  }
}

variable "api_token" {
  description = "Owner API token (AV_API_TOKEN). Marked sensitive; supply it through TF_VAR_api_token or a secrets backend, never a committed file."
  type        = string
  sensitive   = true
}

variable "database_url" {
  description = "External PostgreSQL URL (postgresql+asyncpg://...). Required: the chart does not run a database."
  type        = string
  sensitive   = true
}

variable "redis_url" {
  description = "External Redis URL. Required for the Bloom filter, replay protection and cross-replica token revocation."
  type        = string
  sensitive   = true
}

variable "ingress_host" {
  description = "Public hostname. Empty leaves the ingress disabled."
  type        = string
  default     = ""
}

variable "extra_values" {
  description = "Extra chart values as a YAML string, merged last."
  type        = string
  default     = ""
}
