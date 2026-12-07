mock_provider "google" {
  override_during = plan

  mock_resource "google_compute_network" {
    defaults = {
      self_link = "https://www.googleapis.com/compute/v1/projects/example-gke-network/global/networks/blue"
    }
  }

  mock_resource "google_compute_subnetwork" {
    defaults = {
      self_link = "https://www.googleapis.com/compute/v1/projects/example-gke-network/regions/europe-west4/subnetworks/blue-subnet"
    }
  }
}

variables {
  project_id   = "example-gke-network"
  region       = "europe-west4"
  network_name = "blue"
  cidrs = {
    nodes         = "10.64.0.0/24"
    pods          = "192.168.240.0/22"
    services      = "10.64.1.0/24"
    control_plane = "172.31.255.240/28"
  }
}

run "refuse_preview_without_opt_in" {
  command         = plan
  expect_failures = [var.enable_preview]
}

run "refuse_targeted_network_without_opt_in" {
  command = plan

  plan_options {
    target = [google_compute_network.oce]
  }

  expect_failures = [var.enable_preview]
}

run "plan_dedicated_network" {
  command = plan

  variables {
    enable_preview = true
  }

  assert {
    condition = (
      !google_compute_network.oce.auto_create_subnetworks &&
      !google_compute_network.oce.delete_default_routes_on_create &&
      google_compute_subnetwork.oce.network == google_compute_network.oce.self_link &&
      google_compute_subnetwork.oce.region == "europe-west4" &&
      google_compute_subnetwork.oce.stack_type == "IPV4_ONLY" &&
      google_compute_subnetwork.oce.private_ip_google_access
    )
    error_message = "Use a custom VPC with the default route and a regional IPv4 subnet with Private Google Access."
  }

  assert {
    condition = (
      google_compute_router.oce.network == google_compute_network.oce.self_link &&
      google_compute_router.oce.region == "europe-west4" &&
      google_compute_router_nat.oce.router == google_compute_router.oce.name &&
      google_compute_router_nat.oce.region == "europe-west4" &&
      google_compute_router_nat.oce.type == "PUBLIC" &&
      google_compute_router_nat.oce.nat_ip_allocate_option == "AUTO_ONLY" &&
      google_compute_router_nat.oce.source_subnetwork_ip_ranges_to_nat == "LIST_OF_SUBNETWORKS" &&
      one(google_compute_router_nat.oce.subnetwork).name == google_compute_subnetwork.oce.self_link &&
      one(google_compute_router_nat.oce.subnetwork).source_ip_ranges_to_nat == toset(["ALL_IP_RANGES"])
    )
    error_message = "Public Cloud NAT must cover all ranges of this subnet alone through the regional router."
  }

  assert {
    condition = output.gke_tfvars == {
      project_id         = "example-gke-network"
      region             = "europe-west4"
      subnet_name        = google_compute_subnetwork.oce.name
      pod_range_name     = "blue-pods"
      service_range_name = "blue-services"
      control_plane_cidr = "172.31.255.240/28"
      } && output.network == {
      vpc                = google_compute_network.oce.self_link
      subnet             = google_compute_subnetwork.oce.self_link
      node_cidr          = "10.64.0.0/24"
      secondary_cidrs    = { blue-pods = "192.168.240.0/22", blue-services = "10.64.1.0/24" }
      control_plane_cidr = "172.31.255.240/28"
    }
    error_message = "Export exactly the existing GKE network inputs and match the inventory to both named secondary ranges."
  }
}

run "refuse_invalid_names" {
  command = plan
  variables {
    enable_preview = true
    project_id     = "bad_project"
    region         = "europe-west4-a"
    network_name   = "this-prefix-would-leave-too-little-room-for-derived-names"
  }
  expect_failures = [var.project_id, var.region, var.network_name]
}

run "refuse_host_bits" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { nodes = "10.64.0.1/24" })
  }
  expect_failures = [var.cidrs]
}

run "refuse_range_extending_outside_private_space" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { pods = "192.168.0.0/15" })
  }
  expect_failures = [var.cidrs]
}

run "refuse_insufficient_per_node_pod_blocks" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { pods = "192.168.240.0/23" })
  }
  expect_failures = [var.cidrs]
}

run "refuse_wrong_control_plane_size" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { control_plane = "172.31.255.224/27" })
  }
  expect_failures = [var.cidrs]
}

run "refuse_duplicate_subnet_ranges" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { services = "10.64.0.0/24" })
  }
  expect_failures = [google_compute_network.oce]
}

run "refuse_control_plane_inside_pod_range" {
  command = plan
  variables {
    enable_preview = true
    cidrs          = merge(var.cidrs, { control_plane = "192.168.243.240/28" })
  }
  expect_failures = [google_compute_network.oce]
}
