# Recover or remove the EKS example

## Stop on an interrupted operation

Stop other writers and preserve the original private directory, keys,
database and volumes. Use the original kubeconfig, context and approved
plugin policy. In every resumed shell set `POLICY_FILE` to the approved
absolute path and run `export KUBERC="${POLICY_FILE:?}"` before any kubectl
read. Leave `KUBECTL_KUBERC` unset or `true`. Each attempt has a directory under `$RUN_DIR/argo`.
`state.json` records the last completed phase. `pending.json` means a write
may have started. Its attempt directory contains the intended writes in
`writes.jsonl` and any comparison, accepted Application and operation
records collected before interruption.

```bash
cd "$RUN_DIR/argo"
if test -f pending.json; then cat pending.json; fi
k=(kubectl --kubeconfig "${KUBECONFIG:?}" --context "${CONTEXT:?}")
"${k[@]}" -n argocd get applications.argoproj.io
"${k[@]}" -n oce-system get jobs,pods,deployment,pvc
```

For each affected Application, save a fresh private read. Match UID, spec,
the attempt directory name in `status.operationState.operation.info`, both
requested and resolved revisions, sync status and health. Check the Job and
Pods. A prior healthy rollout can remain visible after a failed verification.
Observe running operations until their outcome is known.

- **Before any write**, correct the input and run the same stage again if
  there is no pending record and the live state still matches.
- **After a possible write**, leave the pending record intact and reconcile
  each operation against its actual object. Never clear it to retry. If a
  stage completed outside the helper, retain the verified evidence and
  continue manually through the [OCE recovery procedure](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/guides/deploy/argocd-sync.md#recover-or-stop).
  Use your own accepted Application, attempt records and kubeconfig. This
  helper cannot automatically adopt partial installations.
- **Interrupted bootstrap** may leave committed migrations, administrator
  registration or Installation data even if the Job is absent. Preserve the
  original Job and credentials. Check [incomplete bootstrap recovery](https://github.com/openclaw/openclaw-enterprise/blob/fbfd678c5923c91607d09c155a8ceaae7a954f29/docs/reference/authentication/service-api-keys.md#recover-an-incomplete-bootstrap).
  If identity or commit state is uncertain, keep the installation isolated.
  Use a separate fresh installation for another trial.
- **Verification or configuration changes** must preserve the protected ID,
  chart and image pins. Stop on pending migrations or unexplained identity
  drift. For changed Envoy peers, review the current image and addresses and
  stage a new immutable file and checksum. The helper only repeats its exact
  activation. Transfer control to the documented manual workflow for later
  changes, keeping protected Helm overrides aligned with the reviewed site
  values. Never revert to bootstrap. This example has no coordinated upgrade
  or automatic rollback.

## Remove in dependency order

1. Remove Agents and their tenant grants while OCC is available. Preserve
   backups, database access, matching encryption keys, owner files and the
   inventory of claims, volumes and external secret versions.
2. Inspect parents and finalizers. Stop any parent that could recreate or
   cascade-delete an Application. Remove the standalone Applications without
   cascading. Retire dedicated resources individually in reverse order,
   starting with OCC, then OpenShell and finally Sandbox. Check every CRD
   consumer before deleting any API. Preserve shared objects.
3. Retire projects, GatewayClass, policies, ESO mappings and operator-owned
   Secrets only after checking their consumers. Orphaned ESO targets persist.
   Keep keys as long as encrypted data remains.
4. Keep `install_controllers` true until consumers are gone. Then set it false,
   review and apply the platform plan to remove the Helm releases. Inspect
   retained CRDs, Secrets, claims and finalizers. Namespace deletion can erase
   resources from several owners, so Terraform prevents it. After explicit
   review, transfer each namespace out of platform state without destroying
   it. For example, back up state, inspect `terraform state list` and use
   `terraform state rm 'kubernetes_namespace_v1.platform["argocd"]'` for that
   exact namespace. Repeat only for the reviewed addresses. Keep ownership
   records and remove disposable namespaces separately. Run only a reviewed
   destroy plan afterwards. A normal apply could try to recreate them.
5. Finish the platform teardown, including the StorageClass, before
   [removing the foundation](../../aws-eks/README.md#remove-an-evaluation-cluster).
   Verify retained volumes, snapshots, secret recovery windows and ongoing
   charges independently.
