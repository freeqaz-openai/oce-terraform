locals {
  pod_range_name     = "${var.network_name}-pods"
  service_range_name = "${var.network_name}-services"
}

resource "google_compute_network" "oce" {
  name                            = var.network_name
  auto_create_subnetworks         = false
  delete_default_routes_on_create = false

  lifecycle {
    precondition {
      condition     = var.enable_preview
      error_message = "Set enable_preview = true to plan the Google network preview."
    }

    # Two CIDRs overlap if either network contains the other's first address.
    precondition {
      condition = alltrue(flatten([
        for name, cidr in var.cidrs : [
          for other_name, other in var.cidrs :
          cidrsubnet("${cidrhost(other, 0)}/${split("/", cidr)[1]}", 0, 0) != cidr
          if other_name != name
        ]
      ]))
      error_message = "Use disjoint node, Pod, Service, and control-plane ranges. Also check routes outside this VPC."
    }
  }
}

resource "google_compute_subnetwork" "oce" {
  name                     = "${var.network_name}-subnet"
  network                  = google_compute_network.oce.self_link
  region                   = var.region
  stack_type               = "IPV4_ONLY"
  private_ip_google_access = true
  ip_cidr_range            = var.cidrs.nodes

  secondary_ip_range {
    range_name    = local.pod_range_name
    ip_cidr_range = var.cidrs.pods
  }

  secondary_ip_range {
    range_name    = local.service_range_name
    ip_cidr_range = var.cidrs.services
  }
}

resource "google_compute_router" "oce" {
  name    = "${var.network_name}-router"
  network = google_compute_network.oce.self_link
  region  = var.region
}

resource "google_compute_router_nat" "oce" {
  name                               = "${var.network_name}-nat"
  router                             = google_compute_router.oce.name
  region                             = google_compute_router.oce.region
  type                               = "PUBLIC"
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.oce.self_link
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
}
