terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.17"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.36"
    }
  }
}

# Bind both providers before they can modify the cluster. Use the foundation
# endpoint and CA directly. The AWS CLI issues short-lived credentials.
locals {
  token_args = ["--region", var.cluster.region, "eks", "get-token", "--cluster-name", var.cluster.name, "--output", "json"]
}

provider "kubernetes" {
  host                   = var.cluster.endpoint
  cluster_ca_certificate = base64decode(var.cluster.certificate_authority_data)
  insecure               = false

  exec {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "aws"
    args        = local.token_args
    env         = { AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = "true" }
  }
}

provider "helm" {
  kubernetes {
    host                   = var.cluster.endpoint
    cluster_ca_certificate = base64decode(var.cluster.certificate_authority_data)
    insecure               = false

    exec {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "aws"
      args        = local.token_args
      env         = { AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = "true" }
    }
  }
}
