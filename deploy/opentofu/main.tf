provider "kubernetes" {
  config_path    = pathexpand(var.kubeconfig_path)
  config_context = var.kube_context == "" ? null : var.kube_context
}

provider "helm" {
  kubernetes {
    config_path    = pathexpand(var.kubeconfig_path)
    config_context = var.kube_context == "" ? null : var.kube_context
  }
}

resource "kubernetes_namespace" "this" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of" = "aether-vault"
    }
  }
}

resource "helm_release" "aether_vault" {
  name      = var.release_name
  namespace = kubernetes_namespace.this.metadata[0].name
  chart     = var.chart_path

  # The chart's migration pre-install hook needs its Secret first; waiting makes a failed rollout fail the apply.
  wait    = true
  timeout = 600

  set {
    name  = "replicaCount"
    value = var.replica_count
  }

  dynamic "set" {
    for_each = var.image_tag == "" ? [] : [var.image_tag]
    content {
      name  = "image.tag"
      value = set.value
    }
  }

  set_sensitive {
    name  = "auth.apiToken"
    value = var.api_token
  }

  set_sensitive {
    name  = "database.url"
    value = var.database_url
  }

  set_sensitive {
    name  = "redis.url"
    value = var.redis_url
  }

  dynamic "set" {
    for_each = var.ingress_host == "" ? [] : [var.ingress_host]
    content {
      name  = "ingress.hosts[0].host"
      value = set.value
    }
  }

  dynamic "set" {
    for_each = var.ingress_host == "" ? [] : [true]
    content {
      name  = "ingress.enabled"
      value = "true"
    }
  }

  values = var.extra_values == "" ? [] : [var.extra_values]
}
