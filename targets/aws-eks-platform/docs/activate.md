# Bootstrap once and start the worker

Continue after [the dependency sync](../README.md#3-sync-the-dependencies)
in the same private Bash session. Keep one writer throughout. On any
interruption or failed check, [inspect the original attempt](recovery.md).

## Prepare operator inputs

Use a clean OCE checkout at
[`fbfd678c`](https://github.com/openclaw/openclaw-enterprise/tree/fbfd678c5923c91607d09c155a8ceaae7a954f29).
It includes the corrected multi-source instructions and the same chart as
the pinned `d8a68b6` Application. Keep that ancestor available locally.
Set `SITE` to a clean checkout of the private deployment repository. Its
`origin` must match the configured HTTPS URL. Set `OCC_SECRET_DIR` to a
private directory with the two [administrator files](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/production-installation-preparation.md#optional-supply-bootstrap-credentials).
Use mode 0700 for directories and 0600 for files. Keep these owners' files
and backups throughout installation.

```bash
cd "${OCE_CHECKOUT:?}"
test "$(git rev-parse HEAD)" = fbfd678c5923c91607d09c155a8ceaae7a954f29
git cat-file -e d8a68b6edd22374a5f6abde7ab4d8265d7b577bf^{commit}
source docs/snippets/openshell-quickstart/stage-session.sh
cp -R docs/snippets/openshell-quickstart/kubernetes "$RUN_DIR/kubernetes"
install -m 600 docs/snippets/openshell-quickstart/platform-kubernetes.sh "$RUN_DIR/platform.sh"
export AWS_REGION=$(jq -er .region "$RUN_DIR/cluster.json")
export EKS_CLUSTER=$(jq -er .name "$RUN_DIR/cluster.json")
export CLUSTER_NAME="$EKS_CLUSTER" STORAGE_CLASS=encrypted-gp3 CLUSTER_DOMAIN=cluster.local
export PLATFORM_NS=oce-system
PLATFORM=eks
RELEASE=oce
OCE_CHART="$OCE_CHECKOUT/deploy/helm/openclaw-enterprise"
CONTROLLER_IMAGE=$(jq -er '.applications["occ/application"].spec.sources[0].helm.valuesObject.images.controller' "$RUN_DIR/platform.json")
export ENVOY_IMAGE=$(jq -er .envoy_image "$RUN_DIR/platform.json")
owner=(--owner "${OCC_SECRET_DIR:?}")
session=("${owner[@]}" --oce "$OCE_CHECKOUT")
```

Refresh `API_CIDRS` and webhook addresses and run
[prerequisite diagnosis](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/eks-openshell-setup.md#check-the-prepared-resources)
against the installed controllers. Prepare a fresh PostgreSQL database with
separate application and migration roles, verified TLS and exact current
`DATABASE_CIDRS`. Use the schema, grants, secret formats and connectivity
checks in [Prepare OCC after OpenShell is ready](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/snippets/openshell-quickstart/cluster-installation.md#prepare-occ-after-openshell-is-ready).

Set `RUNTIME_IMAGE` to the matching immutable digest reference and
`ADMIN_EMAIL` to the original owner's email. Generate both private inputs.

```bash
assets="$RUN_DIR/kubernetes"
os_ip=$("${k[@]}" -n "$PLATFORM_NS" get service openshell-gateway -o jsonpath='{.spec.clusterIP}')
route_host="occ-gateway-362888b35fce.envoy-gateway-system.svc.$CLUSTER_DOMAIN"
jq -n --arg cluster "$CLUSTER_NAME" --arg runtime "${RUNTIME_IMAGE:?}" \
  --arg storageClass "$STORAGE_CLASS" --arg openshellIP "$os_ip" \
  --argjson proxyCidrs '["127.0.0.1/32"]' -f "$assets/installation.jq" > "$RUN_DIR/installation.json"
jq -n --arg cluster "$CLUSTER_NAME" --arg controller "$CONTROLLER_IMAGE" \
  --arg email "${ADMIN_EMAIL:?}" --arg hostname "$route_host" \
  --argjson databaseCidrs "${DATABASE_CIDRS:?}" --argjson apiCidrs "${API_CIDRS:?}" \
  -f "$assets/values.jq" > "$RUN_DIR/values.json"
```

Review the
images, addresses, private browser origins, placement and Secret references.
Keep channels disabled. Supply the four `occ-*` database, CA, authentication
and routing Secrets through your chosen owner. With ESO, populate only the
[external records](../../aws-eks/docs/managed-services.md#provision-secret-records).
Otherwise use the four Kubernetes Secret creation commands in that guide.

Skip the separate DNS policy, Installation Secret, bootstrap Secret, Helm
install and live Envoy patch. The foundation policies, helper and chart own
those steps.

## Bootstrap with zero workers

Run `"${go_oce[@]}" prepare "${owner[@]}"` once. Inspect the resulting
`$RUN_DIR/argo/bootstrap-values.yaml` for credentials before copying it
into the private site checkout. Keep the whole run directory outside Git.
Use the same offline command here and after binding.

```bash
"${go_oce[@]}" site --site "${SITE:?}"
```

Preparation creates immutable startup and administrator Secrets. The offline
`site` command checks the private record, origin and staged values digest.
It creates `oce/values.yaml` locally and leaves the Git index unchanged.
After binding, run the same command from the reviewed bootstrap commit.
It replaces only the original bootstrap bytes. Keep the checkout exclusive.

To resume, rerun **only** `site` with the same arguments before staging.
It leaves matching bytes intact and prints the next operator action. If
you already staged the file, inspect the index and complete the protected
review. A local match cannot confirm publication or live state. On a
pending attempt, follow [recovery](recovery.md) before continuing.

Helm accepts the generated JSON as YAML. Submit **only the reviewed site
file** through your usual protected workflow. Check out the published
commit in `SITE`. The helper checks its bytes.

```bash
"${go_oce[@]}" bootstrap "${session[@]}" --site "$SITE" --revision "$(git -C "$SITE" rev-parse HEAD)"
```

The helper creates the protected project and Application. It requests a
full, unpruned sync through the destination cluster. It checks the operation,
both revisions, retained Job, Gateway and Deployments. It runs the pinned
OCE request helper inside the ready API Pod, passing the operator key on
stdin. Keep the authenticated `GET /installation` ID and bootstrap Job UID
printed on completion. Running `site` again shows the last recorded IDs
and the next step without contacting the cluster.

## Bind and verify

Check the translated Service and the current Gateway policy before binding.
Inspect the Gateway listener and certificate status as well.

```bash
"${k[@]}" -n envoy-gateway-system get service occ-gateway-362888b35fce -o json |
  jq -e '.spec.type == "ClusterIP" and any(.spec.ports[];
    .protocol == "TCP" and .port == 443 and .targetPort == 10443)'
"${k[@]}" -n oce-system get securitypolicy.gateway.envoyproxy.io oce-agent-gateways-api-key -o json |
  jq -e 'any(.status.ancestors[]?;
    .ancestorRef.name == "oce-agent-gateways" and
    .controllerName == "gateway.envoyproxy.io/gatewayclass-controller" and
    any(.conditions[]?; .type == "Accepted" and .status == "True"))'
```

```bash
"${go_oce[@]}" bind "${session[@]}"
"${go_oce[@]}" site --site "$SITE"
```

Binding verifies the same administrator access, reads the ready peers of
the pinned private Envoy Service and creates a new immutable Installation
Secret. The offline command checks that the only changes from the reviewed
bootstrap values are the phase, Secret name, checksum and worker count.
Review `$RUN_DIR/argo/verify-installation.json` privately. Verify the
runtime pins and exact proxy peers. Review and publish the changed site
file, then use that new commit.

```bash
"${go_oce[@]}" activate "${session[@]}" --site "$SITE" --revision "$(git -C "$SITE" rev-parse HEAD)"
"${go_oce[@]}" repeat "${session[@]}"
```

Activation changes the protected ID, site revision, Secret, checksum and
worker count in one guarded Application update. A new verification hook
must succeed before rollout. Repeat requires another successful hook with
a new UID, the original bootstrap Job and the same authenticated Installation.
Compare the IDs printed after each sync.
Keep the original owner files. Retire the bootstrap Secret yourself only
after verifying the transition and checking all consumers. The service key
has a separate expiry and rotation procedure.

## Continue to an Agent

Use the same private session and the verified settings.

```bash
assets="$RUN_DIR/kubernetes"
INSTALLATION_FILE="$RUN_DIR/argo/verify-installation.json"
VALUES_FILE="$RUN_DIR/argo/verify-values.yaml"
export OCC_SERVICE_KEY_FILE="$RUN_DIR/owner.json"
jq -n --rawfile key "$OCC_SECRET_DIR/admin-service-key" '{data:{key:$key}}' > "$OCC_SERVICE_KEY_FILE"
jq '.drivers.compute.configuration.network.gatewayTrustedProxyCidrs' "$INSTALLATION_FILE" > "$RUN_DIR/trusted-peers.json"
CONSOLE_ORIGIN=$(jq -er .auth.baseUrl "$VALUES_FILE")
NATIVE_ADMIN_DOMAIN=$(jq -er .agentNativeAdmin.domain "$VALUES_FILE")
source "$RUN_DIR/operator-session.sh"
source "$RUN_DIR/platform.sh"
namespace=$(request GET /namespaces | jq -er '[.data[]|select(.name=="default")]|select(length==1)|first.id')
base="/namespaces/$namespace"
deployment_preflight
save_session
```

Follow [browser access](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/snippets/openshell-quickstart/cluster-browser-access.md)
with your protected files. **Before running kubectl in the second terminal
or any resumed session**, set `POLICY_FILE` to the approved local absolute
path and run `export KUBERC="${POLICY_FILE:?}"`. Use the approved client with
`KUBECTL_KUBERC` unset or `true`. The saved OCE session does not restore
this policy. Continue at
[Apply tenant bindings](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/snippets/openshell-quickstart/cluster-installation.md#apply-tenant-bindings),
including restricted Pod Security, per-tenant supervisor grants and per-Agent
Gateway grants. Skip helpers that depend on Helm history. With an approved
model binding, [deploy an Agent](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/deploy-first-agent.md).
Write a workspace marker, repeat verification, read it back and request a
new turn. Verify admission, routing, allowed and denied connections and
actual model execution separately.


On the backing namespace, check that its `openclaw-enterprise.io/gateway`
label matches the private listener selector. Select the actual Agent
HTTPRoute as `ROUTE` and verify the parent. Check the
[routing and file-access controls](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/workspace-routing.md#verify-routing-and-file-access),
including rejection of an invalid API key. A rendered Gateway alone cannot
verify cross-namespace attachment.

```bash
"${k[@]}" -n "${TENANT_NAMESPACE:?}" get httproute "${ROUTE:?}" -o json |
  jq -e 'any(.status.parents[]?;
    .parentRef.name == "oce-agent-gateways" and .parentRef.namespace == "oce-system" and
    any(.conditions[]?; .type == "Accepted" and .status == "True") and
    any(.conditions[]?; .type == "ResolvedRefs" and .status == "True"))'
```
