output "gke_tfvars" {
  description = "Network inputs for the separate gcp-gke root. Export with terraform output -json gke_tfvars after a successful apply."
  value = {
    project_id         = var.project_id
    region             = var.region
    subnet_name        = google_compute_subnetwork.oce.name
    pod_range_name     = local.pod_range_name
    service_range_name = local.service_range_name
    control_plane_cidr = var.cidrs.control_plane
  }
}

output "network" {
  description = "VPC, subnet, and address inventory. Keep the control-plane range free for GKE."
  value = {
    vpc                = google_compute_network.oce.self_link
    subnet             = google_compute_subnetwork.oce.self_link
    node_cidr          = google_compute_subnetwork.oce.ip_cidr_range
    secondary_cidrs    = { for r in google_compute_subnetwork.oce.secondary_ip_range : r.range_name => r.ip_cidr_range }
    control_plane_cidr = var.cidrs.control_plane
  }
}
