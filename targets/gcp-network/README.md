# Optional private-node network for the GKE preview

Use this Terraform root when a **new** [GKE installation](../gcp-gke/) needs a
dedicated VPC. If you already have a suitable subnet, go straight to the GKE
guide. Leave running clusters on their current networks.

This preview creates a custom-mode VPC, one regional IPv4 subnet with Private
Google Access, a Cloud Router, and a Public Cloud NAT gateway. It keeps the
default internet gateway route. NAT covers the primary and all secondary
ranges of this subnet only, including future ranges. Any eligible VM there
can use that egress, subject to your routes and firewall policies. NAT accepts
replies to outbound connections. It provides no inbound operator path.
The root creates no firewall rules, IAM grants, private connections, or
cluster. Live GKE qualification remains open.

For credential-free checks, run `terraform init -backend=false -lockfile=readonly`,
`terraform validate`, and `terraform test` here in a clean copy. Leave
`enable_preview` unset in files and the environment so the tests can verify
the default refusal.

## Choose addresses and budget

Use Terraform 1.12.2 or later in the 1.x series. Select a project with
billing, the Compute Engine API, regional quota, and Application Default
Credentials authorized to manage these four resources. Budget for
[Cloud NAT](https://cloud.google.com/nat/pricing), external IPv4 addresses,
processed traffic, data transfer, and your operator connection. Google
allocates NAT addresses automatically. If a partner requires stable outbound
addresses, use a separately managed network with suitable egress.

Start in `targets/gcp-network`. Use a fresh installation directory and
separate protected state for each root and installation. If you use a remote
backend, assign distinct keys before initialization. Keep state, credentials,
and saved plans private.

```bash
umask 077
cp examples/terraform.tfvars.example terraform.tfvars
```

Edit [the example values](examples/terraform.tfvars.example) for your site.
Choose four disjoint RFC 1918 network addresses. Check connected networks,
database allocations, other clusters, and planned routes for conflicts.
Terraform can check only the four supplied ranges.

| Range | Accepted prefixes | Planning notes |
| --- | --- | --- |
| `nodes` | /9 through /28 | Allow space for reserved subnet addresses, the private endpoint, upgrades, and other clients. |
| `pods` | /9 through /22 | GKE Standard normally allocates a /24 per node. A /22 leaves four blocks for the two pools and replacements. |
| `services` | /16 through /28 | Use a named secondary range. A /28 can fill quickly with system and application Services. |
| `control_plane` | /28 | Keep this block free in your address plan. The network root passes it to GKE without allocating it in the subnet. |

These are preview sizing limits. Check [GKE address capacity](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/alias-ips)
before applying. Prefer the larger capacities in the example when available.

## Apply the network and establish private access

Set `enable_preview = true` in the network inputs. Review the project, region,
four additions, and subnet scope before applying the saved plan.

```bash
terraform init -lockfile=readonly
terraform plan -out=network.tfplan
terraform show network.tfplan
```

```bash
terraform apply network.tfplan
terraform output network
```

Before creating the cluster, arrange an approved operator host in this VPC
and region, or a private connection routed into the region. Verify access to
the host or a private test destination, return routing, DNS, and the source
CIDR seen inside the VPC. Plan TCP 443 access to the private Kubernetes API.
Authorize the narrow routed source in GKE. Keep the connection available
through teardown. Arrange private database connectivity separately.

Check the subnet and routes against the output. Verify egress to required
registries and APIs from a private client on the subnet. Account for
[Cloud NAT and GKE](https://docs.cloud.google.com/nat/docs/nat-product-interactions)
and any organization policies. If these paths are missing, resolve them
before paying for a cluster.

## Pass the network to GKE

After a successful full apply, check the selected network workspace. Use a
fresh `gcp-gke` directory for this installation with no existing input files
or overrides. From the network directory, run this Bash snippet. It refuses
to overwrite the network inputs.

```bash
cd ../gcp-gke && (
  set -eC
  umask 077
  inputs=$(terraform -chdir=../gcp-network output -json gke_tfvars)
  printf '%s\n' "$inputs" > terraform.tfvars.json
)
```

Stop if the export fails. Inspect the JSON. It contains the project, region,
subnet name, two range names, and control-plane CIDR. Terraform loads it alongside
`terraform.tfvars`. Create **only** the following cluster settings in
`terraform.tfvars`, replacing the sample values. Skip copying the full GKE
example. Keep credentials out of both files.

```hcl
enable_preview       = false
zone                 = "us-central1-a"
cluster_name         = "oce-preview"
operator_cidrs       = ["10.20.0.5/32"]
node_service_account = "oce-gke-node@example-oce-project.iam.gserviceaccount.com"
```

Complete the [GKE prerequisites and installation](../gcp-gke/), including
the node identity and cluster administrator. Opt in to the cluster separately
and start its plan at `terraform init`. Check the zone, subnet, ranges,
private endpoint settings, and operator source before applying. Verify
access to the actual private endpoint afterward. The reserved /28 alone
cannot identify the address to use in an OCE profile.

## Recover, retain, or remove

The roots have independent lifetimes. The JSON is a snapshot. Compare it
with fresh output after network changes and review any differences before
updating it. A changed subnet can require replacing a cluster. After an
interrupted apply, use the original inputs and state, reconcile actual
resources, and review a new plan in the affected root before retrying.

To retain the network, keep its state and budget for continuing charges.
Cluster deletion protection leaves NAT and other network resources outside
its scope. To retire the installation, proceed in dependency order.

1. Keep operator access while removing OCE. Account for backups, retained
   disks, load balancers, and database connections.
2. Follow the [GKE teardown](../gcp-gke/) in the cluster root. Review and
   apply the protection change separately, then destroy the cluster.
3. Verify no consumers remain. Coordinate removal of external attachments,
   routes, and the operator host with their owners. A failed VPC deletion
   can still leave a shared subnet without NAT.
4. In the original network root and workspace, review a destroy plan before
   applying it. Verify removal of the four resources and check for remaining
   addresses, disks, and other charges.

```bash
terraform plan -destroy -out=destroy.tfplan
terraform show destroy.tfplan
```

```bash
terraform apply destroy.tfplan
```
