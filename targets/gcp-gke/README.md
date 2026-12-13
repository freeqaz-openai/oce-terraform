# GKE preview for OCE

This target plans a zonal GKE Standard cluster with private Ubuntu nodes, a
private Kubernetes API endpoint, Dataplane V2, and the Compute Engine
Persistent Disk CSI driver. It creates separate single-node AMD64 pools for
the OCE control plane and Agents. The checked handoff prepares
inputs for OCE's own `openclaw` or `codex` profile renderer and Helm chart.
Tests cover mock plans and simulated cluster reads. Live provisioning, Agent
traffic and storage still need verification. This target does not qualify
Strands Box or implement its EKS admission procedure.
[Network isolation](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation)
· [Dataplane V2](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/dataplane-v2)

## Prepare Google Cloud

Choose the network first. You can use an existing subnet or create a new
one with the [optional Google network root](../gcp-network/). That root
supplies the subnet and range settings. Keep its state separate from the
cluster. Either path needs a routed operator connection to the private API.

- Select a dedicated project with billing, the Compute Engine and GKE APIs,
  and quota for the control plane, VMs, and disks. Both pools run in the same
  zone. Check the Regular channel with
  `gcloud container get-server-config --project PROJECT --zone ZONE`.
  Select Kubernetes 1.35 or newer for both pools and the API. If the channel
  default is unsuitable, set `kubernetes_version` to an offered full GKE build.
  It sets the control plane minimum. GKE continues to manage upgrades.
- In that project and region, provide an existing subnet with Private Google
  Access and distinct IPv4 secondary ranges for Pods and Services. Select a
  free control-plane /28 outside the subnet ranges and other connected
  networks. Provide outbound access for image pulls and OCE dependencies,
  such as a Cloud NAT gateway for the private subnet.
- Use a routed operator host in the region. Permit the host's source CIDR
  on the private Kubernetes API. Authenticate Terraform with Application
  Default Credentials authorized to create and delete GKE clusters and node
  pools and read the subnet. The Terraform identity also needs
  `iam.serviceAccounts.actAs` on the node service account.
- Supply a user-managed node service account with
  `roles/container.defaultNodeServiceAccount` in the project. Grant image
  repository read access where required. Use a dedicated GKE administrator
  for Kubernetes setup. Have your project and cluster administrators grant
  its IAM and Kubernetes API permissions before running the handoff.
  [Node service accounts](https://docs.cloud.google.com/kubernetes-engine/security/configure-node-service-accounts)
  · [GKE authorization](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/role-based-access-control)

## Plan and apply

Use Terraform 1.12.2 or later in the 1.x series. In the GKE directory,
prepare the inputs for your chosen network.

- For an **existing subnet**, copy `examples/terraform.tfvars.example`
  to `terraform.tfvars` and fill in the actual values.
- For a **new network from this repository**, follow the
  [network handoff](../gcp-network/README.md#pass-the-network-to-gke).
  Keep the exported `terraform.tfvars.json` alongside the cluster-only
  `terraform.tfvars`. Skip the full example to avoid conflicting values.

Review both the network and the operator route. Set `enable_preview = true`
in the cluster inputs when ready to plan. Keep the state and saved plans private.

```bash
umask 077
terraform init -lockfile=readonly
terraform validate
terraform plan -out=preview.tfplan
terraform show preview.tfplan
```

Review the project, location, operator CIDRs, and resource costs. Applying
creates billable resources.

```bash
terraform apply preview.tfplan
```

## Verify the private cluster

Run these Bash commands from the applied GKE target and Terraform workspace.
For an older checkout, review and apply the output changes first. The new
`oce_cluster` fields identify the private endpoint and public CA. They contain
no client key. Refresh the handoff after endpoint or CA rotation, recreation,
or a change of workspace.

On the routed operator host install Python 3, jq, a current Google Cloud CLI,
[`gke-gcloud-auth-plugin` on PATH](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl)
and compatible kubectl. Use the GKE administrator identity. The checks read the
cluster description, Kubernetes version, Nodes, CSINodes and StorageClasses.
Use a fresh gcloud kubeconfig with the standard plugin and the active account
or Application Default Credentials. The checked commands require permission to
run kubectl without preferences. If your policy requires preferences, use your
approved cluster checks and the [manual profile route](../../README.md#configure-oce-placement).

Keep the protected directory for installation and recovery. Set the OCE checkout
to the release matching your controller and runtime images.

```bash
set -euo pipefail
umask 077
export TF_TARGET_DIR="$PWD"
export OCE_CHECKOUT=/absolute/path/to/openclaw-enterprise
run_root=${XDG_STATE_HOME:-$HOME/.local/state}/oce
install -d -m 700 "$run_root"
OCC_INPUT_DIRECTORY=$(mktemp -d "$run_root/gke.XXXXXXXX")
export OCC_INPUT_DIRECTORY
export KUBECONFIG_FILE="$OCC_INPUT_DIRECTORY/kubeconfig"
export KUBECONFIG="$KUBECONFIG_FILE"
export KUBECTL_KUBERC=false
target=$(terraform output -json oce_cluster)
name=$(jq -er '.name' <<<"$target")
project=$(jq -er '.project_id' <<<"$target")
zone=$(jq -er '.location' <<<"$target")
gcloud container clusters get-credentials "$name" --project "$project" --zone "$zone" --internal-ip
chmod 600 "$KUBECONFIG_FILE"
CONTEXT=$(../../scripts/check_gke.py "$KUBECONFIG_FILE" <<<"$target")
export CONTEXT
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" get storageclass
```

Before using Kubernetes credentials, the helper compares Terraform, the running
GKE cluster and the isolated kubeconfig. It checks the project, zone, name,
private API address, CA and standard auth plugin. It checks the Dataplane V2
and Persistent Disk CSI settings, then reads the Kubernetes server version.
Stop on a mismatch and check the workspace, endpoint, access and cluster health.

## Prepare disks and workload placement

Review any existing `oce-gke-rwo` class with its owner. If absent, create the
supplied Gateway class. It retains balanced Persistent Disks after claim
deletion and waits for a consumer before binding.

```bash
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" create -f examples/storage-class.yaml
```

Keep one default [GCE PD CSI StorageClass](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/persistent-volumes/gce-pd-csi-driver)
with `WaitForFirstConsumer` for dedicated Agent claims. It can differ from the
Gateway class. Review its reclaim policy. A default with `Delete` can remove
workspace disks when claims are deleted. Check quota and mount a
disposable claim in each pool, including a 40 GiB dedicated workspace where
applicable. Install and verify the selected release's node security profiles
on every eligible Agent node, including replacements after GKE upgrades.

## Prepare the OCE profile

Create `$OCC_INPUT_DIRECTORY/site.json` from the
[installation profile inputs](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/installation-profiles.md#prepare-inputs).
For both `openclaw` and `codex`, set digest-pinned images in `site.json`.
`runtime.image` sets the Gateway and Agent images in `installation.yaml`.
`controlPlane.controllerImage` sets `images.controller` in `values.yaml`.
Leave `images.gateway` and `images.agent` out of Helm values.
Supply private TLS PostgreSQL, DNS, Gateway, certificate and proxy settings.
Keep credentials in the protected OCE Secret inputs. Omit example placement,
Gateway storage and `controlPlane.clusterCidrs` values so the helper can fill
them. Extra node labels are preserved.

```bash
export OCC_PROFILE_INPUT="$OCC_INPUT_DIRECTORY/profile-input.json"
../../scripts/prepare-profile --target-dir "$TF_TARGET_DIR" \
  --gke-kubeconfig "$KUBECONFIG_FILE" \
  --input "$OCC_INPUT_DIRECTORY/site.json" --output "$OCC_PROFILE_INPUT"
```

The helper repeats the cluster check. Each final selector must match at least
one Ready node after excluding cordoned, deleting and hard-tainted nodes.
Every remaining match must be in the intended pool and zone, run Linux amd64
and kubelet 1.35 or newer, and have the PD driver registered. If a StorageClass
sets `allowedTopologies`, at least one eligible node for that workload must
have labels matching a complete term. The helper requires the Gateway class
to match `runtime.gatewayNodeSelector` on the `control` pool and the default
class for dedicated Agent disks to match `runtime.nodeSelector` on the
`agents` pool.

Both profiles use `runtime.gatewayStorageClassName` for the Gateway disk.
The dedicated Codex Gateway runs on the `control` pool. The embedded OpenClaw
Gateway runs alongside the Agent on the `agents` pool. Because you choose the
profile later, the helper warns if the Gateway class excludes every eligible
Agent node. Dedicated Codex can proceed. Before using `openclaw`, make sure
the Gateway class also allows at least one eligible node matching
`runtime.nodeSelector`, then rerun the helper with a new output file.

Repeat after node replacements and upgrades. The check cannot predict
capacity, mounts, admission or network reachability.

Review the private Kubernetes API `/32` for TCP 443. A conflicting site
address or port stops preparation. Keep these traffic paths separate.

- **Kubernetes API egress.** [GKE Dataplane V2](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/network-policy)
  excludes Pod and Service addresses from `ipBlock`. Use the private control
  plane destination. The OCE prerequisite diagnostic compares its own
  `apiCidrs` inventory against the Service IP and EndpointSlice addresses.
  Keep that inventory separate from the GKE Helm profile. Avoid copying
  the Service IP, the full control-plane range or an EKS inventory. Exercise
  API access, DNS, TLS PostgreSQL and a denied destination under the restricted
  initialization policy. Check the policies rendered by your OCE release.
  The [stock control-plane rule](https://github.com/openclaw/openclaw-enterprise/blob/0e95433b077d247f1c247f6e4e56c4b53b2700e0/deploy/helm/openclaw-enterprise/templates/networkpolicies.yaml#L38-L52)
  allows OCE API and Worker Pods to reach any destination on any port,
  including internal services. It does not select Agent or Sandbox Pods.
- **GitHub sign-in through Keycloak.** Check DNS, routing and TLS from
  the OCE API to Keycloak's token and signing key (JWKS) URLs and separately
  from Keycloak to GitHub. Avoid pinning rotating IP addresses.
- **Webhook ingress.** Verify admission through each prerequisite webhook.
  Check the actual source, firewall and policy for the webhook's Pod port.
- **Agent status.** Determine `controlPlane.pluginStatusProxySourceCidrs` from
  observed proxy sources. With a test Agent, run the
  [status-port checks](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/operate/network-isolation.md#check-the-status-port)
  across eligible nodes. Verify OCC diagnostics, successful operator Pod proxy
  access on 18791 and denied native access on 8080. If GKE proxies from a Pod
  IP, a wider CIDR cannot admit it on Dataplane V2. Resolve that compatibility
  issue before relying on status access.

Use the Node.js version and installed dependencies from the matching
OCE checkout. Choose `codex` instead of `openclaw` for dedicated Codex and
supply the reviewed `runtime.codexSeccompProfile`. Render into the protected
directory with the checked kubeconfig.

```bash
cd "$OCE_CHECKOUT"
export OCC_PROFILE=openclaw
node scripts/render-installation-profile.ts --profile "$OCC_PROFILE" \
  --input "$OCC_PROFILE_INPUT" --out-dir "$OCC_INPUT_DIRECTORY"
jq -e '.ok == true' "$OCC_INPUT_DIRECTORY/preflight.json"
```

Review warnings and the paired `values.yaml` and `installation.yaml`. Follow
[production preparation](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/production-installation-preparation.md#configure-the-installation)
in the same shell using the rendered files. Complete the shared credential and
configuration checks, workspace access and GKE traffic checks, then use
the matching OCC installation procedure. Verify a saved Agent and the traffic
paths above before admitting users. For GitHub through Keycloak, complete
the first browser sign-in with a controlled test account. Sign out and repeat
in a fresh browser session. Confirm both sign-ins reach the same OCE user.
If only first sign-in fails, check the
[Keycloak broker return path](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/oidc-operations.md#first-github-sign-in-fails-through-keycloak).

## Tear down

Keep the private operator route until application cleanup finishes. Return
to the original cluster workspace. Before removing OCE, match volume handles
to the disks you will retain and identify load balancers. With the verified
operator environment from above, start with this inventory.

```bash
cd "$TF_TARGET_DIR"
target=$(terraform output -json oce_cluster)
project=$(jq -er '.project_id' <<<"$target")
CONTEXT=$(../../scripts/check_gke.py "$KUBECONFIG_FILE" <<<"$target")
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" get pv \
  -o custom-columns=PV:.metadata.name,RECLAIM:.spec.persistentVolumeReclaimPolicy,DISK:.spec.csi.volumeHandle
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" get services,ingresses -A
gcloud compute disks list --project "$project"
gcloud compute forwarding-rules list --project "$project"
```

The Google lists cover the whole project. Review ownership, Gateway resources,
database connections and backups separately. If the cluster is unavailable,
reconcile the inventory with your backups and cloud records before proceeding.
Remove OCE and account for retained resources. Disks and addresses can
continue to incur costs.

Turn off `deletion_protection` in `terraform.tfvars` and verify that this is
the only planned change.

```bash
terraform plan -out=unprotect.tfplan
terraform show unprotect.tfplan
```

Apply the reviewed change and inspect the separate cluster destruction plan.

```bash
terraform apply unprotect.tfplan
terraform plan -destroy -out=destroy.tfplan
terraform show destroy.tfplan
```

After confirming the target and every deletion, apply the saved plan.

```bash
terraform apply destroy.tfplan
```

If you also created the optional network, verify the cluster is gone before
deciding whether to [retain or remove the network](../gcp-network/README.md#recover-retain-or-remove).
