# NODE_SYNC KNOWLEDGE BASE

HA sync-group replication: primary → replicas for clients, policies, configs, crypto, providers, AntiZapret settings. 22 modules; sibling `rate_limit/` (3 files: `SlidingWindowLimiter`, `LazyRateLimiter`, `MemoryRateLimitBackend` — redis optional, import only inside `RedisRateLimitBackend.__init__`).

## STRUCTURE
- `groups.py` — de-facto utility module + HA RBAC guards (`require_ha_primary_for_client_ops` etc., 10+ external importers).
- `replicate.py` — `ReplicateOperation` registry + `replicate_to_replicas` / `finalize_replicate_outcome` (all replica status/audit/notify side effects live here).
- `client_sync.py` / `policy_sync.py` / `config_sync.py` / `provider_sync.py` / `antizapret_sync.py` — per-domain replication, highest fan-in on `policy_sync.maybe_replicate_policy_op`.
- `vpn_state_sync.py` (657 LOC) — crypto copy / runtime re-block; circular with `replicate`, imports are function-level.
- `push_full.py` — destructive 9-step full restore; `verify.py` parity checks; `reconcile_worker` background loop; `fingerprints.py` (node agent imports it too).

## CONVENTIONS
- Empty `__init__.py`: import the concrete module, never the package.
- Two sync modes: `sync_mode == "auto"` gates every replica mutation via `is_auto_sync_enabled`; manual mode keeps `sync_group_id` on primary rows only.
- Shadow `VpnConfig` pattern: replica rows linked via `ha_primary_config_id` + `sync_group_id`; constructed only through `get_shadow_configs`/`upsert_shadow_config`.
- New replication ops register in `_OPERATION_REGISTRY`, not in `replicate_to_replicas` branches.
- `make_*_callable(group_id)` background-task convention returning `{"message", "output", "success"}`; progress `(percent, stage, message|None)`.
- Cross-process group lock: flock `/run/adminpanelaz/ha-locks/group-N.lock` (`HA_GROUP_LOCK_DIR` overridable).
- A successful operation never clears `failed`/`drift` (`has_open_problem`); only verify or a full sync does.
- DNS / OpenVPN tuning goes through `replica_apply.REPLICA_OPERATIONS`; the change stays in `replica_pending_changes` until the replica accepts it, because verify cannot read it from disk.
- Client operations of a group share one waiting task; `shared_crypto_sync` copies the state once per replica and protocol.
- Node access only via `get_adapter_for_node`; no direct shell/systemd.

## ANTI-PATTERNS (THIS PROJECT)
- Never hold a DB transaction across a replica network call — commit before each iteration.
- Never trust a loaded `group.sync_status`; claim with `try_claim_pending` (atomic UPDATE + commit), check with `group_is_pending` fresh query. Never leave a group `pending`: wrap work in `fail_group_on_error`; `recover_stuck_pending_groups` is the safety net.
- Never invoke Push full from incremental auto-heal; heal paths are per-domain.
- Never rebuild `.ovpn` on replicas with `client.sh 7` — copy profiles from primary, pass `recreate_profiles=False` for replica applies.
- Distinguish drift from error: `ReplicaRuntimeError` = copied but runtime not applied (a `drift`, not an `error`).
- New per-node files must join `CONFIG_FINGERPRINT_EXCLUDE` or Verify flaps.
- Never mutate replicas outside `replicate_to_replicas`/`finalize_replicate_outcome` (leaves `sync_status` stale).
- Broad `except Exception` banned (BLE001) except the two annotated best-effort subnet rollbacks in `antizapret_sync.py`.

## COMMANDS
```bash
cd backend && PYTHONPATH=. pytest tests/test_vpn_state_sync.py tests/test_node_sync_push_full.py tests/test_ha_client_sync_async.py -q
backend/.venv/bin/ruff check backend/app/services/node_sync backend/app/services/rate_limit   # from repo root
```
Toggles: `NODE_SYNC_RECONCILE_*`, `NODE_SYNC_AUTO_HEAL*`, `NODE_SYNC_AUTO_REPLICATE_*`, `NODE_SYNC_REPLICATE_DOALL`.
