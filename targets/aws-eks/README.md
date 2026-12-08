# Prepare Amazon EKS for OpenClaw Enterprise

Use this Terraform reference to create a dedicated IPv4 Amazon Elastic
Kubernetes Service (EKS) cluster for OpenClaw Enterprise (OCE). It provisions a
VPC across two availability zones, private EC2 worker pools, EKS add-ons and
operator access. You can also provision [managed PostgreSQL, RDS Proxy and
Secrets Manager](docs/managed-services.md). Finish Kubernetes and database
preparation, then use the OCE
checkout and OpenClaw Control Plane (OCC) CLI for installation.

Use a dedicated account or cluster approved for this evaluation. The OpenShell
Gateway receives cluster-wide Kubernetes permissions in operator mode.
[Read the OCE EKS requirements](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/eks-openshell-setup.md#prepare-aws-infrastructure).

## 1. Make an infrastructure plan

Install Terraform 1.10 or later, AWS CLI v2, Python 3, jq, and kubectl
compatible with the selected Kubernetes version. Keep an OCE checkout that matches
the images and chart you will install. Authenticate Terraform in the target
commercial AWS account. Use an existing IAM role in that account for Kubernetes
administration. The Terraform caller needs permission to provision the
resources in the plan, including IAM roles and the EKS access entry for that
operator role. Planning also requires `iam:GetRole`, `ec2:DescribeAvailabilityZones`,
`ec2:DescribeInstanceTypes`, and `ec2:DescribeInstanceTypeOfferings` to verify
the exact role, zones, and x86_64 node choices. Check EC2 launch capacity
and service quotas separately.

The default plan needs one free zonal NAT slot in each selected zone and two
Elastic IP addresses in the Region. Check the regional Elastic IP quota before
applying.

For a new cluster, select zones with capacity. For a disposable or cost-sensitive
cluster, you can set `single_nat_gateway_zone` to a selected zone with a free slot.
Both private subnets then share one NAT gateway and one Elastic IP address.
An outage in that zone interrupts internet access for both worker pools.
Traffic from the other zone can incur cross-zone charges.

On a serving cluster with two gateways, switching to one removes the other
NAT gateway and releases its Elastic IP address. Schedule this change during
a maintenance window. Existing connections through the retired gateway can
break, and external allowlists may need the surviving gateway's address.
[AWS NAT gateway availability](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html).

### Optional Codex seccomp profile

If your node runtime blocks the Codex sandbox, follow the
[OCE Codex sandbox guide](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/codex-sandbox.md)
to capture the baseline and generate and review the profile. Keep its provenance.
Use this option only for nodes matching that baseline. The JSON goes into
Terraform state and EC2 user data. Keep credentials out of it.

From the EKS target directory, put the reviewed profile in a private, ignored
variables file **before planning**. Preserve the final newline.

```bash
umask 077
jq -n --rawfile profile /secure/codex-bwrap.json \
  '{agent_seccomp_profile_json: $profile}' > seccomp.auto.tfvars.json
```

Without a profile both pools keep the existing launch template. **Enabling or
removing a profile replaces the Agent node group.** Plan downtime, stop Agent
work and protect persistent data before changing it. Changing the profile while
enabled rolls the Agent nodes. Keep workloads paused until you verify the
replacement nodes and update the Installation. The control pool keeps its
original template.

On the managed AL2023 image, EKS merges the Agent cloud-init part with node
bootstrap data. It requests a root-owned file with mode `0644` under
`/var/lib/kubelet/seccomp`. The default relative path is
`openclaw/codex-<sha256>.json`. Set `agent_seccomp_profile_path` for a versioned
path ending in the same digest and `.json`. Terraform checks the path, size and
basic profile shape. Review the actual syscall rules yourself.

### Plan and apply

From this repository checkout, enter the AWS EKS target and create a private variables file.

```bash
set -euo pipefail
umask 077
cd "$(git rev-parse --show-toplevel)/targets/aws-eks"
TF_TARGET_DIR=$PWD
OCE_CHECKOUT=/absolute/path/to/openclaw-enterprise
export TF_TARGET_DIR OCE_CHECKOUT
cp examples/terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars before planning.
terraform init -lockfile=readonly
terraform validate
aws sts get-caller-identity
terraform plan -out=foundation.tfplan
./scripts/check-nat-quota foundation.tfplan
```

The saved-plan check requires
`servicequotas:GetServiceQuota`, `ec2:DescribeNatGateways`, and
`ec2:DescribeSubnets` in the plan's AWS account. It compares additional gateways
in the plan with current usage. Pending, available, and deleting gateways count
toward the quota. If a zone lacks capacity, select zones with free slots or use
the single-gateway option, then save and check a new plan. Other concurrent
changes can still consume the remaining capacity.
[AWS NAT gateway quotas and troubleshooting](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-troubleshooting.html#nat-gateway-troubleshooting-quota).

Check the account, region, availability zones, IP ranges, node counts,
database settings, and operator role before approval. Review charges for EKS,
EC2 nodes, NAT gateways, the EC2, STS, and Secrets Manager interface endpoints
in both zones, managed RDS PostgreSQL, RDS Proxy, KMS keys, EBS, data
processing, and logging. Keep state and saved plans private. For shared
operation, configure an access-controlled remote state backend before applying.

Managed database and secret resources are opt-in. Before enabling them,
review [costs, roles, encryption and recovery](docs/managed-services.md).
Use the separate managed and proxy examples linked from that guide.
Never put a password, database URL or secret value in Terraform inputs.

The Kubernetes API is private by default. Arrange HTTPS access from the VPC or
a connected network, including on the control plane security group. If you use
the public endpoint, set `api_public_access_cidrs` to the approved, stable IPv4
egress CIDRs for your operator. The workers still use the private endpoint.
[AWS endpoint access](https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html).

```bash
terraform apply foundation.tfplan
```

## 2. Select the applied cluster

For the [Argo CD example](../aws-eks-platform/), select the credential owner's
approved kuberc policy **before any kubectl read**. Use a qualified client,
leave `KUBECTL_KUBERC` unset or `true`, set `POLICY_FILE` to the absolute
policy path and run `export KUBERC="${POLICY_FILE:?}"`. Carry that policy
into every new operator shell. The policy renderer has a separate,
command-local exception requiring the credential owner's permission.

Use AWS credentials for the configured operator role and run from a host that
can reach the Kubernetes API. Keep the run directory for later verification
and cleanup. The handoff compares the applied Terraform output with the active
EKS cluster, then writes a new private kubeconfig. It prints the context name.

If you use AWS Systems Manager Session Manager for private access, start
port forwarding through a managed node that can reach the EKS API. Forward
the EKS endpoint hostname on port 443 to a local port other than 443. Add
`--tunnel-port PORT` to `prepare-kubeconfig` with that local port. Kubectl
connects to `127.0.0.1` and still verifies the EKS hostname and certificate
authority. Keep the session running and configure any local proxy to bypass
`127.0.0.1`.
[Start a Session Manager port-forwarding session to a remote host](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html#sessions-remote-port-forwarding).

```bash
umask 077
run_root=${XDG_STATE_HOME:-$HOME/.local/state}/oce
install -d -m 700 "$run_root"
RUN_DIR=$(mktemp -d "$run_root/eks.XXXXXXXX")
KUBECONFIG_FILE="$RUN_DIR/kubeconfig"
CONTEXT=$(./scripts/prepare-kubeconfig "$KUBECONFIG_FILE")
EKS_CLUSTER_ARN=$(terraform output -json oce_cluster | jq -er '.arn')
export RUN_DIR KUBECONFIG_FILE CONTEXT EKS_CLUSTER_ARN
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" get nodes -L oce-role
```

Both `oce-role=control` and `oce-role=agents` need Ready nodes. A successful
kubeconfig handoff verifies EKS identity and TLS inputs. The Kubernetes read
verifies that the current operator can reach and authenticate to the API.
If it times out, check your endpoint route or stable egress allowlist. If AWS
denies access or kubectl reports an authentication error, check the current identity,
the operator access entry, and `eks:DescribeCluster` permission.
[AWS kubeconfig requirements](https://docs.aws.amazon.com/eks/latest/userguide/create-kubeconfig.html).

For the [Argo CD evaluation path](../aws-eks-platform/), continue there now and
skip the remaining installation steps here. The platform root owns storage
and the controller releases. Keep this shell and the verified cluster inputs.

## 3. Prepare networking, storage, and OCE dependencies

Review existing StorageClasses before creating the supplied encrypted default.
Resolve any existing default or existing `encrypted-gp3` class with its owner.
The class uses `WaitForFirstConsumer` for volume placement and retains the EBS
volume when its claim is deleted.

```bash
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" get storageclass
kubectl --kubeconfig "$KUBECONFIG_FILE" --context "$CONTEXT" create -f examples/encrypted-gp3.yaml
```

Follow [Prepare the system add-ons for strict NetworkPolicy](docs/system-network-policies.md)
from the AWS EKS target directory. It collects the current Kubernetes API addresses,
renders policies from applied Terraform outputs, and prepares CoreDNS and EBS CSI
before you persist `strict_network_policy = true` and apply the reviewed plan.
Prepare the policies for your other controllers and admission webhooks before
that transition. Verify real DNS, allowed and denied traffic, and webhook
admission after the strict-mode rollout.

Provision and mount a disposable claim, and keep node capacity in its availability
zone. If using a localhost seccomp profile, verify the installed bytes and run
the disposable sandbox probe from the Codex guide on every eligible Agent
node, including replacements. The pool label alone admits new nodes immediately.
For Compute placement, add a second selector to the site's `runtime.nodeSelector`,
for example `example.com.node-restriction.kubernetes.io/codex-profile: reviewed-v1`.
Use a unique value for each reviewed profile and runtime combination. Enforce
NodeRestriction and restrict label writes to the verifier. Apply the label to
individual nodes only after verification, never through pool labels. Revoke it
before changing a verified node. For OpenShell, enforce the same eligibility
through its placement or cluster admission controls because it does not inherit
the Compute selector. Keep Agents stopped if you cannot enforce eligibility.

If Terraform supplies the profile, compare `terraform output -json agent_seccomp_profile`
with the approved digest and file on each node. Set `runtime.codexSeccompProfile`
to `localhost_profile` in the Installation only after verification.

Prepare private TLS-verified PostgreSQL with separate app and migrator roles,
supported images and registry access, the Gateway and certificate controllers,
and the selected OCE profile. Keep application and model credentials in the
protected OCE inputs.
[OCE installation preparation](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/production-installation-preparation.md) ·
[OCE compute requirements](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/reference/drivers/kubernetes-compute.md#requirements).

## 4. Check the foundation and install OCE

Run the foundation check from the AWS EKS target directory using the operator
role. It checks EKS identity and CA, Ready nodes in both pools, strict VPC CNI
settings, add-on rollouts, and the encrypted default StorageClass.

Compare eligible nodes by zone with your volume placement. The check excludes
cordoned nodes and nodes with `NoSchedule` or `NoExecute` taints.
`PreferNoSchedule` is a preference, so those nodes still count. These counts
cannot guarantee that a Pod will start or a volume will bind.

The check requires the credential owner's permission to use kubectl without
preferences. The command below scopes that exception to the helper process.
Use it only after approval. If your policy requires kubectl preferences for
all reads, use your approved infrastructure workflow. Complete the
traffic, admission, and volume checks before installing OCE. When using a tunnel,
pass the same `--tunnel-port PORT` to the foundation check.

```bash
OCC_INPUT_DIRECTORY=$(mktemp -d "$RUN_DIR/occ.XXXXXXXX")
KUBECONFIG_FILE="$OCC_INPUT_DIRECTORY/kubeconfig"
CONTEXT=$(env -u KUBERC KUBECTL_KUBERC=false ./scripts/prepare-kubeconfig --check "$KUBECONFIG_FILE")
export OCC_INPUT_DIRECTORY KUBECONFIG_FILE CONTEXT
cd "$OCE_CHECKOUT"
```

The command writes the kubeconfig directly to the protected OCE input directory
after the checks pass. If a check fails, correct the reported condition and
repeat the check before changing directories.

Save your [site settings](../../README.md#configure-oce-placement) in
`$OCC_INPUT_DIRECTORY/site.json`. Choose the refresh procedure for the
matching OCE checkout. In both cases use the newly checked kubeconfig,
review API egress and webhook ingress separately, and refresh any affected
policies before continuing.

### Releases with both `--inventory-eks` and `--require-kuberc`

Keep `KUBECTL_KUBERC` unset or `true` and set `POLICY_FILE` to the credential
owner's approved absolute plugin policy path. Continue in the same shell
with the [Terraform handoff and address refresh](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/production-installation-preparation.md#use-a-terraform-managed-eks-cluster).
Keep the fresh `inventory` value in this Bash session. Omit
`controlPlane.clusterCidrs` from the site file to use the reviewed addresses.

```bash
"${TF_TARGET_DIR:?}/../../scripts/prepare-profile" --target-dir "$TF_TARGET_DIR" \
  --input "${OCC_INPUT_DIRECTORY:?}/site.json" \
  --eks-inventory <(printf '%s\n' "${inventory:?Refresh and review the EKS addresses first}") \
  --output "$OCC_INPUT_DIRECTORY/profile-input.json"
```

The helper reads `oce_placement` and `oce_cluster` from the selected
Terraform workspace. It checks the inventory cluster ARN and context against
the applied cluster ARN and its prepared `oce-<name>` alias. It copies only
distinct private IPv4 `/32` API addresses. If your site already lists
addresses, the sets must match. The helper does not copy webhook addresses or
apply policies.

The helper validates the timestamp format but cannot prove the addresses are
current. Repeat discovery after a cluster change, including recreation under
the same name.

### Releases missing either inventory or policy flag

Return to `$TF_TARGET_DIR` and repeat [manual discovery](docs/system-network-policies.md#manual-discovery)
against the new `KUBECONFIG_FILE`. Review both `API_CIDRS` and `webhook_cidrs`.
Set `controlPlane.clusterCidrs` in the site file to the reviewed `API_CIDRS`
array. The manual inventory lacks the timestamp required by `--eks-inventory`,
so omit that argument.

```bash
cd "$OCE_CHECKOUT"
"${TF_TARGET_DIR:?}/../../scripts/prepare-profile" --target-dir "$TF_TARGET_DIR" \
  --input "${OCC_INPUT_DIRECTORY:?}/site.json" \
  --output "$OCC_INPUT_DIRECTORY/profile-input.json"
```

### Install from the prepared profile

Use the installation procedure for your selected OCE release to prepare the
namespace and Secrets, check prerequisites, and run `occ installation install`.
Keep the receipt with the original run directory.

## Remove an evaluation cluster

Verify the account, region, cluster, and original state. Remove OCE workloads,
then settle their load balancers and retained EBS volumes with their owners.
For managed services, complete [database and key retention](docs/managed-services.md#retain-data-before-removal)
before changing deletion protection, disabling either option or destroying state.
For an external database, coordinate cleanup with its owner.
From the AWS EKS target directory,
save a destruction plan and check for remaining EBS CSI volumes and Firewall Manager
replicas. Use credentials for the plan's account. The check reads the VPC, volumes,
and security groups. A nonzero exit means the check found matching resources or
could not complete. Confirm volume retention with each owner and ask the Firewall
Manager administrator to review reported replicas. An empty inventory covers only
these two checks. Review the plan before applying it.

```bash
cd "$TF_TARGET_DIR"
terraform plan -destroy -out=destroy.tfplan
./scripts/check-destroy-dependencies destroy.tfplan
```

After confirming retention and cleanup with the owners, review the deletions and apply the saved plan.

```bash
terraform apply destroy.tfplan
```

[OCE cleanup guide](https://github.com/openclaw/openclaw-enterprise/blob/main/docs/guides/deploy/eks-cleanup.md).
