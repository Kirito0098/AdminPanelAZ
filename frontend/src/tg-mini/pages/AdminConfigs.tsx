import '@/tg-mini/styles/configs.css'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, FileKey, Plus, Search, UserRound } from 'lucide-react'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import ConfigActionDialog, { type ConfigFeedback } from '@/tg-mini/components/ConfigActionDialog'
import CreateConfigDialog from '@/tg-mini/components/CreateConfigDialog'
import MiniListToolbar, {
  matchesProtocolFilter,
  matchesSearchQuery,
  type ProtocolFilter,
} from '@/tg-mini/components/MiniListToolbar'
import MiniNodeSelector from '@/tg-mini/components/MiniNodeSelector'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { getTgConfigs, getTgAdminConfigFiles, sendTgAdminConfig } from '@/tg-mini/api'
import { getUsers } from '@/api/users'
import { guessInstallPlatform } from '@/tg-mini/lib/platformMeta'
import { splitProfileFilesByRoute } from '@/tg-mini/lib/profileFiles'
import { featureEnabledProtocols, protocolFilterForVpnType } from '@/tg-mini/lib/vpnVisibility'
import { adminConfigsSubtitle } from '@/tg-mini/lib/subtitles'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import type { InstallPlatform, TgMiniConfig, TgMiniConfigFile, User } from '@/types'

/** Admin «Конфиги»: все конфиги на активном узле, полное управление (без CSV). */
export default function AdminConfigs({ createRequested, onCreateHandled }: {
  createRequested?: boolean
  onCreateHandled?: () => void
} = {}) {
  const { settings, features, featuresReady } = useTgAuth()
  const [configs, setConfigs] = useState<TgMiniConfig[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [owner, setOwner] = useState('all')
  const [protocol, setProtocol] = useState<ProtocolFilter>('all')
  const [showCreate, setShowCreate] = useState(false)
  const [activeConfig, setActiveConfig] = useState<TgMiniConfig | null>(null)
  const [files, setFiles] = useState<TgMiniConfigFile[]>([])
  const [selectedPath, setSelectedPath] = useState('')
  const [sheetLoading, setSheetLoading] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)
  const [feedback, setFeedback] = useState<ConfigFeedback | null>(null)
  const [platform, setPlatform] = useState<InstallPlatform>(() => guessInstallPlatform())
  const [users, setUsers] = useState<User[]>([])
  const downloads = features.qr_downloads !== false

  const listRequest = useRef(0)
  const sheetRequest = useRef(0)

  const load = useCallback(async (options?: { silent?: boolean }) => {
    const request = ++listRequest.current
    if (options?.silent) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const data = await getTgConfigs()
      if (request !== listRequest.current) return
      setConfigs(data.configs)
    } catch (err) {
      if (request !== listRequest.current) return
      setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      if (request === listRequest.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!features.user_management) {
      setUsers([])
      return
    }
    let active = true
    void getUsers()
      .then((rows) => { if (active) setUsers(rows) })
      .catch(() => { if (active) setUsers([]) })
    return () => { active = false }
  }, [features.user_management])

  const availableProtocols = useMemo(() => featureEnabledProtocols(features), [features])
  const openvpnEnabled = availableProtocols.includes('openvpn')
  const wireguardEnabled = availableProtocols.includes('wireguard')
  const awg2Enabled = availableProtocols.includes('amneziawg2')
  const protocolOptions = useMemo<ProtocolFilter[]>(
    () => ['all', ...availableProtocols],
    [availableProtocols],
  )

  useEffect(() => {
    if (protocol !== 'all' && !protocolOptions.includes(protocol)) {
      setProtocol('all')
    }
  }, [protocol, protocolOptions])

  const visible = useMemo(() => configs.filter((config) => {
    const bucket = protocolFilterForVpnType(config.vpn_type)
    return bucket && protocolOptions.includes(bucket)
  }), [configs, protocolOptions])

  const matches = useMemo(() => visible.filter((config) => {
    if (owner === 'mine' && !config.is_mine) return false
    if (owner === 'orphan' && config.owner_username) return false
    if (owner === 'unlinked' && (!config.owner_username || config.owner_telegram_linked !== false)) return false
    return matchesSearchQuery(`${config.client_name} ${config.owner_username ?? ''}`, search)
  }), [visible, owner, search])

  const protocolCounts = useMemo(() => {
    const counts: Record<ProtocolFilter, number> = {
      all: matches.length,
      openvpn: 0,
      wireguard: 0,
      amneziawg2: 0,
    }
    for (const config of matches) {
      const bucket = protocolFilterForVpnType(config.vpn_type)
      if (bucket) counts[bucket] += 1
    }
    return counts
  }, [matches])

  const filtered = matches.filter((config) => matchesProtocolFilter(config.vpn_type, protocol))
  const filtering = search.trim() !== '' || owner !== 'all' || protocol !== 'all'
  const resetFilters = () => {
    setOwner('all')
    setProtocol('all')
    setSearch('')
  }

  const openActions = async (config: TgMiniConfig) => {
    setActiveConfig(config)
    setFeedback(null)
    setPlatform(guessInstallPlatform())
    const request = ++sheetRequest.current
    setFiles([])
    setSelectedPath('')
    if (!downloads) {
      setSheetLoading(false)
      return
    }
    setSheetLoading(true)
    try {
      const data = await getTgAdminConfigFiles(config.id)
      if (request !== sheetRequest.current) return
      setFiles(data.files)
      const { vpn, antizapret } = splitProfileFilesByRoute(data.files)
      setSelectedPath((vpn[0] ?? antizapret[0] ?? data.files[0])?.path ?? '')
    } catch (err) {
      if (request !== sheetRequest.current) return
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка загрузки файлов',
      })
      setFiles([])
    } finally {
      if (request === sheetRequest.current) setSheetLoading(false)
    }
  }

  const closeSheet = () => {
    sheetRequest.current++
    setActionLoading(false)
    setSheetLoading(false)
    setActiveConfig(null)
    setFiles([])
    setSelectedPath('')
    setFeedback(null)
  }

  const handleSend = async (destination: 'self' | 'owner') => {
    if (!activeConfig || !selectedPath || !downloads) return
    const request = sheetRequest.current
    setActionLoading(true)
    setFeedback(null)
    try {
      const result = await sendTgAdminConfig(activeConfig.id, {
        path: selectedPath,
        destination,
        platform,
      })
      if (request !== sheetRequest.current) return
      setFeedback({ tone: result.sent ? 'success' : 'error', text: result.message, sent: result.sent })
    } catch (err) {
      if (request !== sheetRequest.current) return
      setFeedback({
        tone: 'error',
        text: err instanceof ApiError ? err.message : 'Ошибка отправки',
      })
    } finally {
      if (request === sheetRequest.current) setActionLoading(false)
    }
  }

  useEffect(() => {
    if (createRequested && featuresReady && !loading) {
      if (availableProtocols.length) setShowCreate(true)
      onCreateHandled?.()
    }
  }, [createRequested, featuresReady, loading, onCreateHandled, availableProtocols.length])

  if (featuresReady === false) {
    return <div className="tg-mini-skeleton tg-mini-skeleton-section" aria-busy="true" />
  }

  return (
    <div className="tg-mini-dashboard mc-page space-y-3">
      <MiniPageHeader
        title="Конфиги"
        subtitle={loading || error ? undefined : adminConfigsSubtitle(visible.length)}
        onRefresh={() => void load({ silent: true })}
        refreshing={refreshing || loading}
      />

      {features.nodes && <MiniNodeSelector
        onChanged={() => {
          closeSheet()
          setShowCreate(false)
          setConfigs([])
          resetFilters()
          void load()
        }}
      />}

      {availableProtocols.length > 0 && (
        <Button type="button" className="w-full gap-2" onClick={() => setShowCreate(true)} disabled={loading}>
          <Plus size={18} aria-hidden />
          Создать конфиг
        </Button>
      )}

      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading || refreshing} />}

      {visible.length > 0 && (
        <>
          <MiniListToolbar
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="Имя клиента или владелец"
            protocol={protocol}
            onProtocolChange={setProtocol}
            protocolCounts={protocolCounts}
            protocolOptions={protocolOptions}
          />
          <div className="mc-results">
            <label>
              <UserRound size={16} aria-hidden />
              <select aria-label="Фильтр по владельцу" value={owner} onChange={(e) => setOwner(e.target.value)}>
                <option value="all">Все владельцы</option>
                <option value="mine">Мои</option>
                <option value="orphan">Без владельца</option>
                <option value="unlinked">Без Telegram</option>
              </select>
            </label>
            {filtering && <button type="button" onClick={resetFilters}>Сбросить</button>}
            <span role="status">{filtered.length} из {visible.length}</span>
          </div>
        </>
      )}

      {loading && !configs.length ? (
        <div className="tg-mini-skeleton tg-mini-skeleton-section" aria-busy="true" />
      ) : !error && !filtered.length ? (
        <div className="tg-mini-filter-empty">
          {visible.length ? <Search size={20} aria-hidden /> : <FileKey size={22} aria-hidden />}
          <p className="text-sm font-medium">{visible.length ? 'Ничего не найдено' : 'Нет конфигов'}</p>
          <p className="text-xs text-muted-foreground">
            {!availableProtocols.length
              ? 'Нет включённых протоколов'
              : visible.length ? 'Измените поиск или сбросьте фильтр' : 'Создайте первый конфиг кнопкой выше'}
          </p>
        </div>
      ) : filtered.length > 0 && (
        <Card className="mc-list">
          <CardContent className="p-0">
            {filtered.map((config) => (
              <button key={config.id} type="button" className="mc-row" onClick={() => void openActions(config)}>
                <span className="mc-name">
                  {config.client_name}
                  <small>
                    {config.owner_username || 'Без владельца'}
                    {config.is_mine ? ' · мой' : config.owner_username && config.owner_telegram_linked === false && (
                      <span className="text-amber-700 dark:text-amber-400"> · без Telegram</span>
                    )}
                  </small>
                </span>
                <ProtocolBadge protocol={config.vpn_type} />
                <ChevronRight size={17} className="text-muted-foreground" aria-hidden />
              </button>
            ))}
          </CardContent>
        </Card>
      )}

      <ConfigActionDialog
        config={activeConfig}
        downloads={downloads}
        files={files}
        selectedPath={selectedPath}
        onSelectedPathChange={(path) => {
          setSelectedPath(path)
          setFeedback(null)
        }}
        platform={platform}
        onPlatformChange={setPlatform}
        loading={sheetLoading}
        actionLoading={actionLoading}
        feedback={feedback}
        isForeignConfig={Boolean(activeConfig && !activeConfig.is_mine)}
        ownerLabel={activeConfig?.owner_username ?? null}
        canManage
        isAdmin
        users={users}
        onClose={closeSheet}
        onSend={(destination) => void handleSend(destination)}
        onConfigDeleted={() => {
          closeSheet()
          void load({ silent: true })
        }}
        onConfigUpdated={() => void load({ silent: true })}
      />

      <CreateConfigDialog
        open={showCreate}
        onOpenChange={setShowCreate}
        currentUserId={settings?.user_id}
        openvpnEnabled={openvpnEnabled}
        wireguardEnabled={wireguardEnabled}
        awg2Enabled={awg2Enabled}
        users={users}
        onCreated={() => void load({ silent: true })}
      />
    </div>
  )
}
