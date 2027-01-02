# Verification matrix

For every machine-checked property: the Lean spec that states it, the tests that run the real code against it, and the other layers
(boundary/mutation, fuzz) that cover the same code. `tests/test_verification_matrix.py` fails if a row names a file that does not exist,
or if a formal target, fuzz target or workflow is missing from this page.

## Formal targets

Columns: Lean spec (`formal/AetherVaultFormal/`), differential test (`tests/`), real code, extra layers.

<!-- AV:MATRIX -->
| Target | Spec | Differential test | Code | Extra layers |
|---|---|---|---|---|
| attributes | Attributes | test_formal_differential_attributes.py | python/av_engine/attributes.py | fuzz: avattributes |
| audit_chain | AuditChain | test_formal_differential_audit_chain.py | python/av_core/audit_chain.py | boundary + mutation; fuzz: audit_export_verify |
| authorize | Authorize | test_formal_differential_authorize.py | python/av_server/authz.py | boundary + mutation |
| budget | Budget | test_formal_differential_budget.py | python/av_areas/evaluation/rules.py | mutation |
| cas_object | CasObject | test_formal_differential_cas_object.py | python/av_core/canonical.py | fuzz: casobj_verify |
| cdc | Cdc | test_formal_differential_cdc.py | src/core.cpp (CdcCutter) | property: test_properties_cdc.py |
| daemon_protocol | DaemonProtocol | test_formal_differential_daemon_protocol.py | python/av_engine/daemon_protocol.py | fuzz: daemon_frame |
| env_quoting | EnvQuoting | test_formal_differential_env_quoting.py | python/av_areas/system/service/docker.py | fuzz: env_file |
| exit_codes | ExitCodes | test_formal_differential_exit_codes.py | python/av_core/errors.py | contract matrix |
| freeze_gate | FreezeGate | test_formal_differential_freeze_gate.py | python/av_core/freeze_gate.py | mutation |
| gc_mark | GcMark | test_formal_differential_gc_mark.py | python/av_server/gc_mark.py | boundary + mutation |
| ignore_rules | IgnoreRules | test_formal_differential_ignore_rules.py | python/av_engine/ignore.py | fuzz: gitignore, avignore |
| merge | Merge | test_formal_differential_merge.py | python/av_engine/merge.py | boundary + mutation |
| merge_base | MergeBase | test_formal_differential_merge_base.py | python/av_engine/merge.py | mutation |
| path_safe | PathSafe | test_formal_differential_path_safe.py | python/av_core/relpath.py | boundary + mutation; fuzz: rel_path, tree_validate |
| pointer | Pointer | test_formal_differential_pointer.py | python/av_engine/pointer.py | fuzz: pointer |
| policy_gate | PolicyGate | test_formal_differential_policy_gate.py | python/av_areas/evaluation/rules.py | boundary + mutation |
| rate_limit | RateLimit | test_formal_differential_rate_limit.py | python/av_server/rate_limit.py | boundary + mutation |
| plans | Plans | test_formal_differential_plans.py | python/av_server/plan_rules.py | property + boundary |
| ref_names | RefNames | test_formal_differential_ref_names.py | python/av_core/refnames.py | boundary + mutation; fuzz: ref_name |
| rev_parse | RevParse | test_formal_differential_rev_parse.py | python/av_engine/revparse.py | boundary + mutation; fuzz: rev_parse |
| review_gate | ReviewGate | test_formal_differential_review_gate.py | python/av_core/review_gate.py | mutation |
| semdiff | Semdiff | test_formal_differential_semdiff.py | python/av_engine/semdiff.py | |
| signing_canonical | SigningCanonical | test_formal_differential_signing_canonical.py | python/av_core/signing.py | boundary + mutation |
| stage_workers | StageWorkers | test_formal_differential_stage_workers.py | python/av_engine/stage_math.py | |
| update_check | UpdateCheck | test_formal_differential_update_check.py | python/av_cli/update_check.py | |
| driver_read_plan | DriverReadPlan | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/readplan.py | mutation |
| driver_snapshot | DriverSnapshot | test_formal_differential_driver.py | python/av_sdk/storage.py (cover_problem) | mutation |
| driver_serve | DriverServe | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/hydration.py | mutation |
| driver_paths | DriverPaths | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/names.py | mutation |
| driver_lifecycle | DriverLifecycle | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/lifecycle.py | mutation |
| driver_ipc_auth | DriverIpcAuth | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/ipcauth.py | mutation |
| driver_config | DriverConfig | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/config.py | mutation |
| driver_capability | DriverCapability | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/capability.py | mutation |
| driver_retry | DriverRetry | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/retry.py | mutation |
| driver_connections | DriverConnections | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/connections.py | mutation |
| driver_bandwidth | DriverBandwidth | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/bandwidth.py | mutation |
| driver_admission | DriverAdmission | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/admission.py | mutation |
| driver_coalesce | DriverCoalesce | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/coalesce.py | mutation |
| driver_evict | DriverEvict | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/eviction.py | mutation |
| driver_segments | DriverEvict | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/eviction.py | mutation |
| driver_droporder | DriverEvict | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/eviction.py | mutation |
| driver_window | DriverRangeWindow | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/window.py | mutation |
| driver_handover | DriverHashOnce | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/handover.py | mutation |
| driver_grants | DriverGrants | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/grants.py | mutation |
| driver_blocks | DriverBlocks | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/blocks.py | mutation |
| driver_verifylevel | DriverVerifyLevel | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/verifylevel.py | mutation |
| driver_indexrebuild | DriverIndexRebuild | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/cacheindex.py | mutation |
| driver_jobexpiry | DriverJobExpiry | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/protect.py | mutation |
| driver_hotcopy | DriverHotCopy | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/hotcopy.py | mutation |
| gguf_layout | GgufLayout | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/gguflayout.py + src/core.cpp | mutation |
| driver_tensor_view | DriverTensorView | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/tensorview.py | mutation |
| driver_tune | DriverTune | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/tune.py | mutation |
| driver_cpu_plan | DriverCpuPlan | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/cpuplan.py | mutation |
| driver_history | DriverHistory | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/history.py | mutation |
| driver_receipt | DriverReceipt | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/receipt.py | mutation |
| driver_checkpoint | DriverCheckpoint | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/checkpoint.py | mutation |
| driver_replay | DriverReplay | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/replay.py | mutation |
| driver_restorepoint | DriverRestorePoint | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/restorepoint.py | mutation |
| driver_safemode | DriverSafeMode | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/safemode.py | mutation |
| driver_repair | DriverRepair | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/repair.py | mutation |
| driver_ring | DriverRing | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/ring.py | mutation |
| driver_gpubatch | DriverGpuBatch | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/gpubatch.py | mutation |
| driver_swap | DriverSwap | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/swap.py | mutation |
| driver_save | DriverSave | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/save.py | mutation |
| driver_share | DriverShare | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/share.py | mutation |
| driver_layouts | DriverLayout | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/layouts.py | mutation |
| driver_urls | DriverUrl | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/urls.py | mutation |
| driver_guarantee | DriverGuarantee | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/guarantee.py | mutation |
| driver_difftree | DriverDiffTree | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/difftree.py | mutation |
| driver_provenance | DriverProvenance | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/provenance.py | mutation |
| driver_hints | DriverHint | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/hints.py | mutation |
| driver_agents | DriverAgent | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/agents.py | mutation |
| driver_archive | DriverArchive | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/archive.py | mutation |
| driver_seal | DriverSeal | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/seal.py | mutation |
| driver_workload | DriverWorkload | test_formal_differential_driver.py | python/av_server/workload_rules.py | mutation |
| driver_policy | DriverPolicy | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/policy.py | mutation |
| driver_pairing | DriverPairing | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/pairing.py | mutation |
| driver_peer | DriverPeer | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/peer.py | mutation |
| driver_fabric | DriverFabric | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/fabric.py | mutation |
| driver_writeback | DriverWriteback | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/writeback.py | mutation |
| driver_lake | DriverLake | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/lake.py | mutation |
| driver_fastpath | DriverFastPath | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/fastpath.py | mutation |
| driver_kernelpath | DriverKernel | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/kernelpath.py | mutation |
| driver_lazyblocks | DriverLazyBlocks | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/lazyblocks.py | mutation |
| driver_quiet | DriverQuiet | test_formal_differential_driver.py | python/av_engine/quiet_rules.py | mutation |
| driver_refresh | DriverRefresh | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/refresh.py | mutation |
| driver_ipcframe | DriverIpcFrame | test_formal_differential_driver.py | python/av_engine/daemon_protocol.py | differential |
| object_codec | ObjectCodec | test_formal_differential_driver.py | python/av_core/codec.py + src/ungroup.cpp | |
| driver_readahead | DriverReadahead | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/readahead.py | mutation |
| driver_pinned | DriverPinned | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/mountstate.py | mutation |
| driver_unmount | DriverUnmount | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/mountstate.py | mutation |
| driver_overlay | DriverOverlay | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/overlay.py | mutation |
| driver_journal | DriverJournal | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/ovjournal.py | mutation |
| driver_sweep | DriverSweep | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/leftovers.py | mutation |
| driver_concurrent | DriverConcurrent | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/trace.py | mutation |
| driver_progress | DriverProgress | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/trace.py | mutation |
| driver_crash | DriverCrash | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/trace.py | mutation |
| driver_mountindex | DriverMountIndex | test_formal_differential_driver.py | packaging/aether-vault-driver/av_driver/rules/mountindex.py | mutation |
| import_order | ImportOrder | test_formal_differential_import.py | python/av_integrations/rules/history.py | boundary + mutation |
| ref_name_map | RefNameMap | test_formal_differential_import.py | python/av_integrations/rules/refnames.py | boundary + mutation |
| import_path | ImportPath | test_formal_differential_import.py | python/av_integrations/rules/paths.py | boundary + mutation |
| plugin_hosts | PluginTrust | test_formal_differential_import.py | python/av_integrations/rules/plugins.py | boundary |
| migration_order | MigrationOrder | test_formal_differential_import.py | python/av_integrations/rules/order.py | boundary |
| plugin_trust | PluginTrust | test_formal_differential_import.py | python/av_integrations/rules/plugins.py | boundary + mutation |
| store_index | StoreIndex | test_formal_differential_import.py | python/av_integrations/rules/plugins.py | boundary + mutation |
| plugin_compat | PluginCompat | test_formal_differential_import.py | python/av_integrations/rules/plugins.py | boundary + mutation |
| migration_lease | MigrationLease | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | - |
| migration_approval | MigrationApproval | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | - |
| migration_window | MigrationWindow | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | - |
| permission_map | PermissionMap | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | - |
| migration_fair | MigrationFair | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | - |
| migration_rules | MigrationRules | test_formal_differential_migration_center.py | python/av_integrations/rules/organisation.py | boundary + mutation |
| legal_hold | LegalHold | test_formal_differential_legal_hold.py | python/av_server/holds_rules.py | - |
| migration_manifest | MigrationManifest | test_formal_differential_migration_certificate.py | python/av_integrations/rules/manifest.py | boundary + mutation |
| migration_certificate | MigrationCertificate | test_formal_differential_migration_certificate.py | packaging/aether-vault-plugin-sdk/av_plugin_sdk/certificate.py | - |
| migration_status | MigrationStatus | test_formal_differential_import.py | python/av_integrations/rules/health.py | - |
| sync_decision | SyncDecision | test_formal_differential_import.py | python/av_integrations/rules/sync.py | - |
| migration_compose | MigrationCompose | test_formal_differential_import.py | python/av_integrations/rules/compose.py | - |
| migration_resume | MigrationResume | test_formal_differential_import.py | python/av_integrations/rules/journal.py | mutation |
| migration_finalize | MigrationFinalize | test_formal_differential_import.py | python/av_integrations/rules/journal.py | mutation |
<!-- /AV:MATRIX -->

AV Driver: the proofs cover decision logic, not kernel drivers, OS calls or thread timing, which tests cover. The
whole-system specs (`DriverEndToEnd`, `DriverConcurrent`, `DriverProgress`, `DriverCrash`, `DriverIsolation`,
`DriverFailClosed`) are proofs about models, tied to the code by replaying recorded steps. There is no shared `DriverBase`
file: whole-system specs import the single specs where they build on one and otherwise define their own small model.

Kernel code (`native/windows-driver`, `packaging/aether-vault-kmod`) is outside the 100% line rule, and its line coverage
is **not measured**: that needs a kernel built with coverage counters, which the distribution test kernels and Windows do
not offer out of the box. It is exercised in virtual machines only: KASAN and lockdep kernels, 200,000 random calls, 1,000
load cycles, Driver Verifier, the compiler's static analysis on Windows, and 8-hour soaks.

Specs without a generated-case differential test (their Python is checked by property tests instead, listed in
`formal/README.md`): Handoff, SyncRows, Sweeps, SandboxNames, MaskConfig, MachineRemap, QuantStats, Physics, Aero, LeanInventory, Real.

Accounts and billing (v1.11.0): the `Plans` target covers `plan_rules.effective_plan` and `access_state`. Payment adapters,
license signatures, the PIN lock and row-level security are tested, not proven; nothing was run against a real payment provider.

## Fuzz targets

Every target in `fuzz/targets.py` has a seed corpus in `fuzz/corpus/<target>/` and runs in `.github/workflows/fuzz.yml`:
pointer, gitignore, avignore, avattributes, daemon_frame, handoff_avh, json_envelope, commit_json, casobj_verify, audit_export_verify,
policy_pack, sweep_spec, scim_filter, env_file, ref_name, rev_parse, safetensors_header, rel_path, objcodec_decode, tree_validate, read_object, peer_message, source_listing, av_address, overlay_journal, safetensors_view, gguf_view, archive_index, job_bundle, access_rules, volume_attributes, mount_path, mount_index, tensorboard_events, dvc_files, ollama_manifest, delta_log, iceberg_table, annex_keys, label_files, notebook, croissant. C++ libFuzzer harnesses: `fuzz/cpp/`.

## Workflows

| Workflow | Proves |
|---|---|
| `formal.yml` | the Lean build, no `sorry`, case files regenerated and identical, axiom check, inventory |
| `fuzz.yml` | no crash or hang on arbitrary bytes, Python (Atheris) and C++ (libFuzzer) |
| `mutation.yml` | the tests notice a changed operator in the modules above; survivors never grow past `development/mutation-baseline.json` |
| `tests.yml` `cpp-sanitizers` | the native core under ASan, UBSan and TSan |
| `tests.yml` `formal-differential` | the differential tests, without needing Lean |

The whole-system specs join the single ones and have no code or cases of their own: `DriverEndToEnd` (every successful read
returns the mounted commit's bytes), `DriverConcurrent` (under every interleaving a piece in use is verified and untouched),
`DriverProgress` (no deadlock, waiting work ends under a fair scheduler), `DriverCrash` (a crash at any step leaves a sound
repository), `DriverIsolation` (non-interference) and `DriverFailClosed` (a failed or missing check gives an error).
