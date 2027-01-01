import UpdateStatus from "./AntiZapretUpdates";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { retryAntiZapretReplica } from "@/api/client";
type Change = { key: string; title: string; from: string; to: string };
import "./antizapret.css";
import { useReplicaApplyTasks } from "@/components/routing/hooks/useReplicaApplyTasks";
import {
  ArrowUpRight as AzExternal,
  BookOpen as AzBook,
  Route as AzRoute,
  Shield as AzShield,
  Cable as AzCable,
  Cloud as AzCloud,
  Search as AzSearch,
  ToggleRight as AzToggle,
} from "lucide-react";
import { useUnsavedGuard } from "@/hooks/useUnsavedGuard";
import {
  ApiError,
  applyRouting,
  getAntizapretSettings,
  getNodeRemoteHosts,
  getVpnNetworkSettings,
  updateAntizapretSettings,
} from "@/api/client";
import HaReplicaBanner from "@/components/dashboard/HaReplicaBanner";
import { firstNonEmptyRemoteHost } from "@/components/proxy/RemoteHostsCard";
import SettingsAlert from "@/components/settings/SettingsAlert";
import { ConfirmDialogHost } from "@/components/shared/ConfirmDialog";
import PageSectionHeader from "@/components/shared/PageSectionHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import EmptyState from "@/components/ui/EmptyState";
import { InlineProgressBar } from "@/components/ui/ProgressBar";
import Spinner from "@/components/ui/Spinner";
import { useNode } from "@/context/NodeContext";
import { useNotifications } from "@/context/NotificationContext";
import { useBackgroundTaskState, useProgress } from "@/context/ProgressContext";
import { useConfirmDialog } from "@/hooks/useConfirmDialog";
import { useHaReplicaReadonly } from "@/hooks/useHaReplicaReadonly";
import { useLatestRequest } from "@/hooks/useLatestRequest";
import { DOCS } from "@/lib/docsUrls";
import { runLatest } from "@/lib/latestRequest";
import { cn } from "@/lib/utils";
import type { AntizapretSettingField, VpnNetworkSettings } from "@/types";
import { Globe, Play, RefreshCw, Save, Settings2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import ConfigSectionCard from "./ConfigSectionCard";

import ConnectionAddressesCard from "./ConnectionAddressesCard";
import {
  fieldDisplay,
  groupSchema,
  indexSectionsByTitle,
  isFieldOn,
  isFlagOn,
} from "./antizapretConfigSchema";

function envRowValue(rows: VpnNetworkSettings["env_rows"], labelPrefix: string): string {
  const row = rows.find((r) => r.label.startsWith(labelPrefix));
  return row && row.value !== "—" ? row.value : "";
}

type LoadedResult<T> = { ok: true; value: T } | { ok: false; error: unknown };

function loadResult<T>(promise: Promise<T>): Promise<LoadedResult<T>> {
  return promise
    .then((value) => ({ ok: true as const, value }))
    .catch((error: unknown) => ({ ok: false as const, error }));
}

function loadErrorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error && err.message) return err.message;
  return "неизвестная ошибка";
}

function panelHttpsPortIs443(port: string | null | undefined): boolean {
  return (port || "").trim() === "443";
}

export default function AntizapretConfigTab({
  showDns = false,
  showRouting,
  showWarper,
}: {
  showDns?: boolean;
  showRouting?: boolean;
  showWarper?: boolean;
}) {
  const { activeNode, activeNodeHa, syncGroups = [], loading: nodeLoading } = useNode();
  const { success, error: notifyError, warning: notifyWarning } = useNotifications();
  const { trackBackgroundTask } = useProgress();
  const { backgroundTask } = useBackgroundTaskState();
  const haReplicaReadonly = useHaReplicaReadonly();
  const { confirm, dialogProps } = useConfirmDialog();

  const [schema, setSchema] = useState<AntizapretSettingField[]>([]);
  const [saved, setSaved] = useState<Record<string, string>>({});
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [nodeName, setNodeName] = useState<string | null>(null);
  const [httpsPublicPort, setHttpsPublicPort] = useState<string | null>(null);
  // Список remote читается только для подсказки «из списка»: правится он на странице OpenVPN.
  const [savedRemoteHosts, setSavedRemoteHosts] = useState<string[]>([]);
  const [remoteHostsLoaded, setRemoteHostsLoaded] = useState(false);
  const [loadWarnings, setLoadWarnings] = useState<string[]>([]);
  const [applyFirstRemoteToWireguard, setApplyFirstRemoteToWireguard] = useState(false);

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // applying висит до onComplete/onError фоновой задачи doall.sh, а не до ответа API.
  const [applying, setApplying] = useState(false);
  const [applyingTaskId, setApplyingTaskId] = useState<string | null>(null);
  const [needsApply, setNeedsApply] = useState(false);
  const [review, setReview] = useState(false);
  const [changes, setChanges] = useState<Change[]>([]);
  const [restartKeys, setRestartKeys] = useState<string[]>([]);
  const [updating, setUpdating] = useState(false);
  const [report, setReport] = useState<"running" | "failed" | "done" | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [applyOpen, setApplyOpen] = useState(false);
  // Узел, к которому относятся schema/saved/draft: к другому узлу их сохранять нельзя.
  const [loadedNodeId, setLoadedNodeId] = useState<number | null | undefined>(undefined);

  const activeNodeId = activeNode?.id ?? null;
  const requests = useLatestRequest(activeNodeId);
  const formStale = loadedNodeId !== activeNodeId;

  const controlsDisabled = saving || applying || updating || retrying || haReplicaReadonly || formStale;
  const httpsIs443 = panelHttpsPortIs443(httpsPublicPort);
  const backupTcpPortConflict = httpsIs443 && isFlagOn(draft.OPENVPN_BACKUP_TCP);
  const openvpnHostLockedByList =
    !remoteHostsLoaded || Boolean(firstNonEmptyRemoteHost(savedRemoteHosts));
  const lastNodeIdRef = useRef<number | null | undefined>(undefined);
  const loadedNodeIdRef = useRef<number | null | undefined>(loadedNodeId);
  const dirtyRef = useRef(false);

  // Сбрасывает всё, что описывает один узел: чужие значения не должны ни рисоваться, ни сохраняться.
  const resetNodeState = useCallback(() => {
    setSchema([]);
    setSaved({});
    setDraft({});
    setNodeName(null);
    setHttpsPublicPort(null);
    setSavedRemoteHosts([]);
    setRemoteHostsLoaded(false);
    setLoadWarnings([]);
    setApplyFirstRemoteToWireguard(false);
    setNeedsApply(false);
    setLoadedNodeId(undefined);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    setLoadWarnings([]);
    // Ответ запроса, начатого для прежнего узла, к текущему не применяется.
    await runLatest(
      requests,
      () =>
        Promise.all([
          getAntizapretSettings(),
          loadResult(getVpnNetworkSettings()),
          activeNodeId != null
            ? loadResult(getNodeRemoteHosts(activeNodeId))
            : Promise.resolve(null),
        ]),
      {
        apply: ([data, vpn, remotes]) => {
          // Активный узел переключили из другой вкладки: ответ уже не про показанный узел.
          if (data.node_id != null && activeNodeId != null && data.node_id !== activeNodeId) {
            resetNodeState();
            setLoadError("Активный узел сменился — обновите настройки");
            return;
          }
          setSchema(data.schema);
          setRestartKeys(data.restart_keys ?? []);
          setSaved(data.settings);
          setDraft(data.settings);
          setNodeName(data.node_name ?? activeNode?.name ?? null);
          setNeedsApply(false);
          const warnings: string[] = [];
          if (vpn.ok) {
            setHttpsPublicPort(envRowValue(vpn.value.env_rows, "HTTPS_PUBLIC_PORT") || "443");
          } else {
            setHttpsPublicPort(null);
            warnings.push(
              `Не удалось прочитать HTTPS_PUBLIC_PORT из настроек сети панели: ${loadErrorMessage(vpn.error)}. Проверка конфликта с портом 443 недоступна.`,
            );
          }
          if (remotes === null) {
            setSavedRemoteHosts([]);
            setApplyFirstRemoteToWireguard(false);
            setRemoteHostsLoaded(false);
          } else if (remotes.ok) {
            setSavedRemoteHosts(remotes.value.hosts ?? []);
            setApplyFirstRemoteToWireguard(Boolean(remotes.value.apply_to_wireguard));
            setRemoteHostsLoaded(true);
            for (const warning of remotes.value.warnings ?? []) {
              warnings.push(warning);
            }
          } else {
            setSavedRemoteHosts([]);
            setApplyFirstRemoteToWireguard(false);
            setRemoteHostsLoaded(false);
            warnings.push(
              `Не удалось прочитать список remote-адресов узла: ${loadErrorMessage(remotes.error)}. Поля адресов подключения заблокированы до обновления.`,
            );
          }
          setLoadWarnings(warnings);
          setLoadedNodeId(activeNodeId);
        },
        fail: (err) => {
          resetNodeState();
          const message =
            err instanceof ApiError ? err.message : "Не удалось загрузить настройки AntiZapret";
          setLoadError(message);
          notifyError(message);
        },
        settle: () => setLoading(false),
      },
    );
  }, [activeNodeId, activeNode?.name, notifyError, requests, resetNodeState]);

  const group =
    loadedNodeId == null
      ? undefined
      : syncGroups.find(
          (g) => g.primary_node_id === loadedNodeId || g.replica_node_ids.includes(loadedNodeId),
        );
  const ha = group ?? (!formStale ? activeNodeHa : null);
  const groupName = group?.name ?? (!formStale ? activeNodeHa?.group_name : null);
  const primary =
    ha?.primary_node_name ?? (ha?.primary_node_id === loadedNodeId ? nodeName : null);
  const replicas = group?.replica_node_names ?? [];
  const scope = groupName
    ? "HA-группа «" + groupName + "»"
    : "Узел «" + (nodeName || "не выбран") + "»";
  const syncHint =
    ha?.sync_mode === "auto" ? "Автосинхронизация включена" : "Ручная синхронизация";
  const [panel, setPanel] = useState(0);
  const [query, setQuery] = useState("");
  const term = query.trim().toLowerCase();
  const groups = [
    ["Трафик", "Маршрутизация трафика", "Хостинги и CDN", "Другие параметры"],
    ["Защита", "Безопасность сервера", "AdBlock", "Очистка списков"],
    ["Подключение", "Адреса подключения", "Резервные порты", "Подсети клиентов"],
    ["Cloudflare WARP", "Cloudflare WARP"],
  ];
  const allSections = useMemo(() => groupSchema(schema), [schema]);
  const enabledGroups = groups.map(([, ...titles]) =>
    allSections.some((x) => titles.includes(x.title)),
  );
  const current = enabledGroups[panel] ? panel : enabledGroups.indexOf(true);
  const sections = allSections
    .map((section) => ({
      ...section,
      fields: section.fields.filter((f) =>
        [
          section.title,
          fieldDisplay(f).title,
          f.title,
          f.env,
          f.key,
          f.param_label,
          f.description,
        ]
          .join(" ")
          .toLowerCase()
          .includes(term),
      ),
    }))
    .filter((z) => z.fields.length);
  const visible = term
    ? sections.map((x) => x.title)
    : (groups[current]?.slice(1) ?? []).filter((title) =>
        sections.some((section) => section.title === title),
      );
  const describe = (k: string, v: string | undefined) => {
    const f = schema.find((x) => x.key === k);
    return f?.type === "flag"
      ? isFlagOn(v)
        ? "Вкл"
        : "Выкл"
      : f?.options?.find((o) => o.value === v)?.label || v || "Авто";
  };
  const sectionsByTitle = indexSectionsByTitle(sections);
  const { replicaTasks, trackReplicaTasks } = useReplicaApplyTasks();
  useEffect(() => {
    trackReplicaTasks([]);
    setReview(false);
    setChanges([]);
    setFeedback("");
    setReport(null);
    setApplying(false);
    setApplyingTaskId(null);
    setApplyOpen(false);
  }, [activeNodeId, trackReplicaTasks]);
  const dirtyKeys = useMemo(
    () =>
      schema
        .filter((field) => {
          if (field.key === "openvpn_host" && openvpnHostLockedByList) return false;
          return draft[field.key] !== saved[field.key];
        })
        .map((field) => field.key),
    [schema, draft, saved, openvpnHostLockedByList],
  );
  const dirty = dirtyKeys.length > 0;
  const rows = dirtyKeys.map(key => ({
    key, title: schema.find(f => f.key === key)?.title || key, from: describe(key, saved[key]), to: describe(key, draft[key]),
  }));
  const shown = applyOpen ? changes : rows;
  const restart = !applyOpen && dirtyKeys.some(k => restartKeys.includes(k));
  const subnet = shown.some(row => row.key.startsWith("alternative_"));
  const currentNode = useRef(activeNodeId);
  currentNode.current = activeNodeId;
  async function retryReplica(id: number) {
    if (controlsDisabled) return;
    setRetrying(true);
    try {
      const retried = await retryAntiZapretReplica(id);
      if (currentNode.current === activeNodeId) {
        trackReplicaTasks(replicaTasks.map(t => t.node_id === id ? retried : t));
      }
    } catch (e) {
      notifyError(loadErrorMessage(e));
    } finally { setRetrying(false); }
  }
  const dirtySet = useMemo(() => new Set(dirtyKeys), [dirtyKeys]);
  dirtyRef.current = dirty;
  loadedNodeIdRef.current = loadedNodeId;

  const handleRefresh = useCallback(() => {
    if (dirty) {
      confirm({
        title: "Несохранённые изменения",
        description: "Обновить настройки? Несохранённые правки будут потеряны.",
        confirmLabel: "Обновить настройки",
        destructive: true,
        onConfirm: () => {
          resetNodeState();
          void load();
        },
      });
      return;
    }
    void load();
  }, [confirm, dirty, load, resetNodeState]);

  useUnsavedGuard(dirty);

  const handleLoadActiveNode = useCallback(() => {
    if (dirty) {
      confirm({
        title: "Несохранённые изменения",
        description: "Загрузить настройки активного узла? Несохранённые правки будут потеряны.",
        confirmLabel: "Загрузить новый узел",
        destructive: true,
        onConfirm: () => {
          resetNodeState();
          void load();
        },
      });
      return;
    }
    resetNodeState();
    void load();
  }, [confirm, dirty, load, resetNodeState]);

  // При повторном монтировании эффектов useLatestRequest отклоняет ответ
  // первого запроса. Для того же узла тоже нужно запустить загрузку заново.
  useEffect(() => {
    return () => {
      lastNodeIdRef.current = undefined;
    };
  }, []);

  useEffect(() => {
    if (nodeLoading) return;
    if (lastNodeIdRef.current === activeNodeId) return;
    lastNodeIdRef.current = activeNodeId;
    const loadedForNode = loadedNodeIdRef.current;
    if (loadedForNode != null && loadedForNode !== activeNodeId && dirtyRef.current) {
      confirm({
        title: "Несохранённые изменения",
        description:
          "Активный узел сменился. Загрузить настройки нового узла? Несохранённые правки будут потеряны.",
        confirmLabel: "Загрузить новый узел",
        destructive: true,
        onConfirm: () => {
          resetNodeState();
          void load();
        },
      });
      return;
    }
    resetNodeState();
    void load();
  }, [activeNodeId, nodeLoading, confirm, load, resetNodeState]);

  const handleDraftChange = useCallback(
    (key: string, value: string) => {
      if (key === "OPENVPN_BACKUP_TCP" && value === "y" && httpsIs443) {
        confirm({
          title: "Конфликт с портом 443",
          description: (
            <>
              Резервные TCP-порты OpenVPN включают <strong>443</strong>, который уже занят HTTPS
              панели (nginx). Сначала смените «Публичный порт HTTPS» в{" "}
              <Link
                to="/settings/vpn_network"
                className="font-medium text-primary underline-offset-4 hover:underline"
              >
                Настройки → Адрес сайта и HTTPS
              </Link>
              , иначе после «Применить на узле» панель станет недоступна.
            </>
          ),
          confirmLabel: "Всё равно включить",
          alert: {
            variant: "warning",
            title: "Риск потери доступа к панели",
            children:
              "Можно включить флаг, но доступ к панели по HTTPS на 443 пропадёт, пока OpenVPN слушает этот порт.",
          },
          onConfirm: () => setDraft((prev) => ({ ...prev, OPENVPN_BACKUP_TCP: "y" })),
        });
        return;
      }
      setDraft((prev) => ({ ...prev, [key]: value }));
    },
    [confirm, httpsIs443],
  );

  const renderSection = (title: string) => {
    const section = sectionsByTitle.get(title);
    if (!section) return null;
    if (title === "Адреса подключения") {
      return (
        <ConnectionAddressesCard
          key={section.title}
          section={section}
          draft={draft}
          dirtySet={dirtySet}
          disabled={controlsDisabled}
          onDraftChange={handleDraftChange}
          savedRemoteHosts={savedRemoteHosts}
          remoteHostsLoaded={remoteHostsLoaded}
          applyFirstRemoteToWireguard={applyFirstRemoteToWireguard}
        />
      );
    }
    return (
      <ConfigSectionCard
        showRouting={showRouting}
        showWarper={showWarper}
        key={section.title}
        section={section}
        draft={draft}
        dirtySet={dirtySet}
        disabled={controlsDisabled}
        onDraftChange={handleDraftChange}
      />
    );
  };

  const enabledFlags = useMemo(
    () => schema.filter((field) => isFieldOn(field, draft[field.key])).length,
    [schema, draft],
  );

  const save = async () => {
    if (!dirty || controlsDisabled) return;
    if (formStale) {
      notifyError("Настройки этого узла ещё не загружены — обновите их перед сохранением");
      return;
    }
    setSaving(true);
    const targetNodeId = activeNodeId;
    try {
      const updates = Object.fromEntries(dirtyKeys.map((key) => [key, draft[key]]));
      const result = await updateAntizapretSettings(updates);
      if (currentNode.current !== targetNodeId) return;
      setReview(false);
      setReport(null);
      setChanges(prev => {
        const map = new Map(prev.map(row => [row.key, row]));
        for (const row of rows) map.set(row.key, { ...row, from: map.get(row.key)?.from ?? row.from });
        return [...map.values()].filter(row => row.from !== row.to);
      });
      setNeedsApply((prev) => result.needs_apply || (result.changes === 0 && prev));
      success(result.message);
      if (result.antizapret_restarted) {
        success("Служба antizapret перезапущена — правила iptables/WARP применены");
      }
      for (const w of result.warnings ?? []) {
        notifyWarning(w);
      }
      try {
        const refreshed = await getAntizapretSettings();
        if (currentNode.current !== targetNodeId) return;
        // Запись уходит в активный узел: если он сменился по ходу сохранения, черновик не подменяем.
        if (
          refreshed.node_id != null &&
          targetNodeId != null &&
          refreshed.node_id !== targetNodeId
        ) {
          resetNodeState();
          setLoadError("Активный узел сменился во время сохранения — обновите настройки");
          notifyWarning(
            "Правки записаны в узел, который стал активным. Проверьте настройки перед «Применить на узле».",
          );
          return;
        }
        setSaved(refreshed.settings);
        setDraft(refreshed.settings);
      } catch (refreshErr) {
        notifyWarning(
          `Настройки сохранены, но не удалось перечитать их с узла: ${loadErrorMessage(refreshErr)}`,
        );
      }
    } catch (err) {
      setFeedback(loadErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const finishApply = useCallback(() => {
    setApplying(false);
    setApplyingTaskId(null);
  }, []);

  const apply = async () => {
    if (controlsDisabled || dirty || !needsApply) return;
    setApplying(true);
    try {
      const resp = await applyRouting();
      if (currentNode.current !== activeNodeId) return;
      setReport("running");
      trackReplicaTasks(resp.replica_tasks ?? []);
      setApplyingTaskId(resp.task_id);
      trackBackgroundTask(resp.task_id, {
        onComplete: () => {
          if (currentNode.current !== activeNodeId) return;
          setReport("done");
          setChanges([]);
          finishApply();
          setNeedsApply(false);
          success(resp.message || "Маршрутизация применена");
          setApplyOpen(false);
        },
        onError: (task, message) => {
          if (currentNode.current !== activeNodeId) return;
          finishApply();
          setReport("failed");
          setFeedback(task?.error || task?.message || message);
        },
      });
    } catch (err) {
      finishApply();
      setFeedback(loadErrorMessage(err));
    }
  };

  // Страховка: если колбэки трекера перезаписала другая задача, кнопка гаснет по статусу.
  useEffect(() => {
    if (!applyingTaskId || backgroundTask?.task_id !== applyingTaskId) return;
    if (backgroundTask.status === "completed" || backgroundTask.status === "failed") {
      finishApply();
    }
  }, [applyingTaskId, backgroundTask, finishApply]);

  const resetDraft = () => {
    setDraft(saved);
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <HaReplicaBanner />
        <Spinner label="Загрузка конфигурации AntiZapret..." className="py-12" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <HaReplicaBanner />
      <InlineProgressBar active={saving} label="Сохранение настроек..." />
      <InlineProgressBar active={applying} label="Применение на узле…" />

      {loadError ? (
        <div className="space-y-4">
          <PageSectionHeader icon={Globe} title="AntiZapret" />
          <SettingsAlert variant="danger" title="Ошибка загрузки">
            {loadError}
          </SettingsAlert>
          <Button type="button" variant="secondary" onClick={() => void load()}>
            <RefreshCw className="mr-1.5 h-4 w-4" />
            Повторить
          </Button>
        </div>
      ) : schema.length === 0 ? (
        <div className="space-y-4">
          <PageSectionHeader icon={Globe} title="AntiZapret" />
          <EmptyState
            icon={Settings2}
            title="Нет параметров конфигурации"
            description="Не удалось получить список параметров. Проверьте активный узел."
            action={
              <Button type="button" variant="secondary" onClick={() => void load()}>
                Повторить
              </Button>
            }
          />
        </div>
      ) : (
        <>
          <div className="az-head">
            <div>
              <h1>
                AntiZapret <span>{schema.length} параметров</span>
              </h1>
              <div className="az-summary">
                <span>
                  Управление{" "}
                  <a
                    href="https://github.com/GubernievS/AntiZapret-VPN"
                    target="_blank"
                    rel="noopener noreferrer"
                    title="Открыть GubernievS/AntiZapret-VPN на GitHub"
                  >
                    AntiZapret-VPN <AzExternal size={13} />
                  </a>{" "}
                  · {scope}
                </span>
                <span className="az-active">
                  <AzToggle size={15} />
                  Активных опций · {enabledFlags}
                </span>
              </div>
              {ha && (
                <div className="az-members">
                  <span>
                    Основной · <b>{primary || "не определён"}</b>
                  </span>
                  {replicas.length > 0 && (
                    <span title={replicas.join(", ")}>
                      {replicas.length === 1
                        ? "Реплика · " + replicas[0]
                        : "Реплик · " + replicas.length}
                    </span>
                  )}
                  <Link to="/nodes?tab=ha">
                    {syncHint}
                    <AzExternal size={13} />
                  </Link>
                </div>
              )}
            </div>
            <div className="az-tools">
              {showDns && (
                <Link to="/dns">
                  <Globe size={15} />
                  DNS
                </Link>
              )}
              <a href={DOCS.antizapretConfig} target="_blank" rel="noreferrer">
                <AzBook size={15} />
                Инструкция
              </a>
              <Button variant="outline" onClick={handleRefresh} disabled={saving || applying}>
                <RefreshCw size={15} />
                Обновить
              </Button>
            </div>
          </div>
          {loadedNodeId != null && !formStale && (
            <UpdateStatus key={loadedNodeId} id={loadedNodeId} name={nodeName} disabled={controlsDisabled}
              blocked={dirty || needsApply} onBusy={setUpdating} />
          )}
          <div className="az-bar">
            <div className="az-nav">
              {groups.map(([name, ...titles], i) => {
                const Icon = [AzRoute, AzShield, AzCable, AzCloud][i];
                if (!enabledGroups[i]) return null;
                return (
                  <button
                    key={name}
                    aria-pressed={!term && current === i}
                    onClick={() => {
                      setPanel(i);
                      setQuery("");
                    }}
                  >
                    <Icon size={15} />
                    {name}
                    {allSections.some(
                      (x) =>
                        titles.includes(x.title) && x.fields.some((f) => dirtySet.has(f.key)),
                    ) && <span> •</span>}
                  </button>
                );
              })}
            </div>
            <label className="az-search">
              <AzSearch size={16} />
              <input
                type="search"
                aria-label="Поиск параметров"
                placeholder="Поиск по всем параметрам"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
          </div>
          {term && (
            <div className="az-results">
              Найдено параметров — {sections.reduce((n, x) => n + x.fields.length, 0)}{" "}
              <button onClick={() => setQuery("")}>Очистить поиск</button>
            </div>
          )}
          {report && !formStale && (
            <div className="az-report" role="status">
              <header><strong>Результат применения · {scope}</strong>
                <button aria-label="Скрыть результат" onClick={() => setReport(null)}>×</button></header>
              <div data-result={report}><strong>{nodeName}</strong><small>{ha ? "Основной" : "Узел"}</small>
                <span>{report === "done" ? "Применено" : report === "failed" ? feedback : "Применение…"}</span>
              </div>
              {replicaTasks.map(t => (
                <div key={t.task_id} data-result={t.status === "completed" ? "done" : t.status}>
                  <strong>{t.node_name || t.node_id}</strong><small>Реплика</small>
                  <span>{t.status === "completed" ? "Применено" : t.error || t.message || "Выполняется…"}</span>
                  {t.status === "failed" && t.node_id != null && (
                    <Button disabled={controlsDisabled} variant="outline" size="sm" onClick={() => void retryReplica(t.node_id!)}>
                      Повторить
                    </Button>
                  )}
                </div>
              ))}
              {ha?.sync_mode !== "auto" && replicas.map(name => <div key={name}>
                <strong>{name}</strong><small>Реплика</small><span>Нужна ручная синхронизация</span>
              </div>)}
              {ha && <div><Link to="/nodes?tab=ha" className="text-primary">Подробнее о синхронизации HA</Link></div>}
            </div>
          )}
          {formStale && schema.length > 0 && (
            <SettingsAlert variant="warning" title="Настройки другого узла">
              <p>
                {nodeName ? `Показаны настройки узла «${nodeName}». ` : ""}
                Активный узел — «{activeNode?.name ?? "не выбран"}». Черновик не потерян:
                загрузите настройки активного узла, чтобы продолжить.
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-2"
                onClick={handleLoadActiveNode}
                disabled={saving || applying || haReplicaReadonly}
              >
                Загрузить с активного узла
              </Button>
            </SettingsAlert>
          )}

          {loadWarnings.length > 0 && (
            <SettingsAlert variant="warning" title="Часть данных не прочитана">
              <ul className="list-disc space-y-1 pl-4">
                {loadWarnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            </SettingsAlert>
          )}

          {(dirty || needsApply) && (
            <div
              className={cn(
                "az-save sticky top-14 z-30 flex flex-col gap-3 rounded-lg border px-4 py-3 shadow-sm backdrop-blur supports-[backdrop-filter]:bg-background/90 sm:flex-row sm:items-center sm:justify-between",
                dirty
                  ? "border-amber-500/30 bg-amber-500/5"
                  : "border-amber-500/30 bg-background/95",
              )}
            >
              {dirty ? (
                <details className="az-review">
                  <summary>
                    Есть несохранённые изменения ({dirtyKeys.length}) · {scope}
                  </summary>
                  {dirtyKeys.map((k) => (
                    <p key={k}>
                      <b>{schema.find((x) => x.key === k)?.title || k}</b> {describe(k, saved[k])}{" "}
                      → {describe(k, draft[k])}
                    </p>
                  ))}
                </details>
              ) : (
                <div className="text-sm">
                  {scope} · <Badge variant="outline">ждёт применения</Badge>
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                {dirty && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={controlsDisabled}
                    onClick={resetDraft}
                  >
                    Сбросить
                  </Button>
                )}
                {dirty ? (
                  <Button
                    type="button"
                    size="sm"
                    className="w-full sm:w-auto"
                    onClick={() => { setFeedback(""); setReview(true); }}
                    disabled={controlsDisabled}
                  >
                    <Save className="mr-1.5 h-4 w-4" />
                    Сохранить
                  </Button>
                ) : (
                  <Button
                    type="button"
                    size="sm"
                    className="w-full sm:w-auto"
                    onClick={() => { setFeedback(""); setApplyOpen(true); }}
                    disabled={controlsDisabled}
                  >
                    <Play className="mr-1.5 h-4 w-4" />
                    Применить на узле
                  </Button>
                )}
              </div>
            </div>
          )}

          {backupTcpPortConflict && (
            <SettingsAlert variant="warning" title="Конфликт OPENVPN_BACKUP_TCP с портом 443">
              Резервные TCP-порты OpenVPN включают <strong>443</strong>, а панель публикует HTTPS
              на этом же порту. Смените «Публичный порт HTTPS» в{" "}
              <Link
                to="/settings/vpn_network"
                className="font-medium text-primary underline-offset-4 hover:underline"
              >
                Настройки → Адрес сайта и HTTPS
              </Link>{" "}
              перед применением на узле, иначе панель станет недоступна.
            </SettingsAlert>
          )}

          {term && !visible.length && <p role="status">Ничего не найдено.</p>}
          <div
            key={term ? "search" : "panel-" + panel}
            className={
              "az-grid " +
              (term ? "az-filtered " : "") +
              (visible.length === 1 ? "az-single" : "")
            }
          >
            {visible.map((title) => (
              <div
                key={title}
                className={
                  title === "Cloudflare WARP"
                    ? "az-warp"
                    : title === "Адреса подключения"
                      ? "az-address"
                      : ""
                }
              >
                {renderSection(title)}
              </div>
            ))}
          </div>
        </>
      )}

      <ConfirmDialogHost dialogProps={dialogProps} />
      <Dialog open={review || applyOpen} onOpenChange={v => {
        if (!v && !saving && !applying) { setReview(false); setApplyOpen(false); }
      }}>
        <DialogContent className="az-confirm">
          <DialogHeader>
            <DialogTitle>{applyOpen ? "Применить настройки AntiZapret?" : "Сохранить изменения?"}</DialogTitle>
            <DialogDescription>{scope} · Изменений — {shown.length}</DialogDescription>
          </DialogHeader>
          <div className="az-diff">
            <div><span>Параметр</span><span>Было</span><span>Станет</span></div>
            {shown.map(r => <div key={r.key}><strong>{r.title}</strong><span>{r.from}</span><b>{r.to}</b></div>)}
          </div>
          {feedback && <div role="alert" className="az-message">{feedback}</div>}
          <div className="az-message" data-tone={restart || subnet ? "warning" : "info"}>
            <div>
              <strong>{applyOpen ? "Обновление правил маршрутизации" : restart ? "Перезапустится служба AntiZapret" : "Сохранение параметров узла"}</strong>
              <div>{applyOpen
                ? ha ? ha.sync_mode === "auto" ? "Результат будет показан для основного узла и реплик." : "Реплики нужно синхронизировать вручную."
                  : "Узел применит правила маршрутизации. Это может занять несколько минут."
                : restart ? "Во время перезапуска соединение может прерваться." : "После сохранения может потребоваться применение на узле."}
                {subnet && <p>Потребуется пересобрать профили и переподключить клиентов.</p>}
                {backupTcpPortConflict && <p>Порт 443 занят панелью. Резервный порт OpenVPN может нарушить доступ.</p>}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" disabled={saving || applying} onClick={() => { setReview(false); setApplyOpen(false); }}>Отмена</Button>
            <Button type="button" data-action="confirm-az" disabled={controlsDisabled} onClick={() => {
              setFeedback("");
              if (applyOpen) void apply(); else void save();
            }}>{saving || applying ? "Выполняется…" : applyOpen ? "Применить настройки" : "Сохранить изменения"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
