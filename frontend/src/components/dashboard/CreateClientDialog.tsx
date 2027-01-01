import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  Loader2,
  Plus,
  UserPlus,
  UserRound,
  Search,
  Check,
  ChevronDown,
  Cable,
  Shield,
  Layers,
  Gauge,
} from 'lucide-react'
import { Popover, PopoverTrigger, PopoverContent } from '@/components/ui/popover'
import { configOwnerCandidates, formatOwnerLabel } from '@/lib/configOwners'
import { ApiError, createConfig, setClientAccessUntil } from '@/api/client'
import { AWG2_TTL_OPTIONS } from '@/components/awg2/utils'
import { DeviceFields } from '@/components/dashboard/ClientDevice'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import DatePickerField from '@/components/ui/DatePickerField'
import { useProgress } from '@/context/ProgressContext'
import { CLIENT_NAME_HINT, isValidClientName } from '@/lib/clientName'
import { accessDateToIso } from '@/lib/accessUntil'
import { setProfileTrafficLimits } from '@/lib/profileTrafficLimit'
import { panelToday } from '@/lib/trafficPeriod'
import { protocolLabel } from '@/lib/vpnTypes'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import './ClientActionsDialog.css'
import './CreateClientDialog.css'
import type { User, VpnType } from '@/types'

const PROTOCOL_ORDER: VpnType[] = ['openvpn', 'wireguard', 'amneziawg2']

interface OwnerPickerProps {
  users: User[]
  value: number | null
  change: (id: number) => void
  disabled: boolean
}

function OwnerPicker({ users, value, change, disabled }: OwnerPickerProps) {
  const [open, setOpen] = useState(false)
  const [query, search] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)
  const firstOption = useRef<HTMLButtonElement>(null)
  const options = useMemo(() => configOwnerCandidates(users), [users])
  const current = options.find((u) => u.id === value)
  const matches = options.filter((u) => formatOwnerLabel(u).toLowerCase().includes(query.trim().toLowerCase()))
  function choose(u: User) {
    change(u.id)
    setOpen(false)
    search('')
  }
  return (
    <div>
      <Label htmlFor="createConfigOwner">Владелец</Label>
      <Popover
        open={open}
        onOpenChange={(v) => {
          setOpen(v)
          search('')
        }}
        modal
      >
        <PopoverTrigger asChild>
          <button id="createConfigOwner" type="button" disabled={disabled} className="rc-owner">
            <UserRound size={16} />
            <span>{current?.username ?? 'Выбрать владельца'}</span>
            <ChevronDown size={16} />
          </button>
        </PopoverTrigger>
        <PopoverContent className="rc-owners" align="start" aria-label="Выбор владельца">
          <div>
            <Search size={16} />
            <input
              ref={searchRef}
              autoComplete="off"
              placeholder="Поиск по логину"
              aria-label="Поиск владельца"
              value={query}
              onChange={(e) => search(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  if (matches.length) choose(matches[0])
                }
                if (e.key === 'ArrowDown') {
                  e.preventDefault()
                  firstOption.current?.focus()
                }
              }}
            />
          </div>
          <div>
            {!matches.length && <p>Никого не нашли</p>}
            {matches.map((u, index) => (
              <button
                type="button"
                ref={index === 0 ? firstOption : undefined}
                onKeyDown={(e) => {
                  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
                  e.preventDefault()
                  const next =
                    e.key === 'ArrowDown'
                      ? e.currentTarget.nextElementSibling
                      : (e.currentTarget.previousElementSibling ?? searchRef.current)
                  if (next instanceof HTMLElement) next.focus()
                }}
                key={u.id}
                onClick={() => choose(u)}
                aria-pressed={u.id === value}
              >
                <span>{u.username}</span>
                {u.role === 'admin' && <small>Администратор</small>}
                {u.id === value && <Check size={16} />}
              </button>
            ))}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}

interface CreateClientDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  openvpnEnabled: boolean
  wireguardEnabled: boolean
  awg2CreateEnabled: boolean
  awg2Installed?: boolean
  isAdmin: boolean
  currentUserId?: number
  panelUsers: User[]
  haReplicaReadonly: boolean
  onCreated: () => Promise<void> | void
  onSuccess: (message: string) => void
  onError: (message: string) => void
  onWarning: (message: string) => void
  onInfo?: (message: string) => void
  withProgress: <T>(fn: () => Promise<T>, label: string) => Promise<T>
}

export default function CreateClientDialog({
  open,
  onOpenChange,
  openvpnEnabled,
  wireguardEnabled,
  awg2CreateEnabled,
  awg2Installed = false,
  isAdmin,
  currentUserId,
  panelUsers,
  haReplicaReadonly,
  onCreated,
  onSuccess,
  onError,
  onWarning,
  onInfo,
  withProgress,
}: CreateClientDialogProps) {
  const { trackBackgroundTask } = useProgress()
  const availableProtocols = useMemo(
    () =>
      PROTOCOL_ORDER.filter((type) => {
        if (type === 'openvpn') return openvpnEnabled
        if (type === 'wireguard') return wireguardEnabled
        return awg2CreateEnabled && awg2Installed
      }),
    [openvpnEnabled, wireguardEnabled, awg2CreateEnabled, awg2Installed],
  )

  const showAwg2MissingHint = awg2CreateEnabled && !awg2Installed

  const [equipment, setEquipment] = useState({ device: '', os: '' })
  const [clientName, setClientName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedProtocols, setSelectedProtocols] = useState<VpnType[]>([])
  const [completed, setCompleted] = useState<VpnType[]>([])
  const [failure, setFailure] = useState('')
  const failureRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (failure) failureRef.current?.focus()
  }, [failure])
  const [certDays, setCertDays] = useState(3650)
  const [awg2Ttl, setAwg2Ttl] = useState('none')
  const [accessUntilDate, setAccessUntilDate] = useState('')
  const [ownerId, setOwnerId] = useState<number | null>(currentUserId ?? null)
  const [trafficLimitEnabled, setTrafficLimitEnabled] = useState(false)
  const [limitValue, setLimitValue] = useState('50')
  const [limitUnit, setLimitUnit] = useState('GB')
  const [limitPeriodDays, setLimitPeriodDays] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const availableRef = useRef(availableProtocols)
  availableRef.current = availableProtocols

  useEffect(() => {
    if (!open) return
    setSelectedProtocols(availableRef.current)
    setOwnerId(currentUserId ?? null)
  }, [open, currentUserId])

  useEffect(() => {
    if (!open) return
    setSelectedProtocols((prev) => {
      const remaining = availableProtocols.filter((protocol) => !completed.includes(protocol))
      const next = prev.filter((protocol) => remaining.includes(protocol))
      return next.length || completed.length ? next : remaining
    })
  }, [availableProtocols, open, completed])

  const resetForm = () => {
    setCompleted([])
    setFailure('')
    setEquipment({ device: '', os: '' })
    setClientName('')
    setDescription('')
    setSelectedProtocols(availableProtocols)
    setCertDays(3650)
    setAwg2Ttl('none')
    setAccessUntilDate('')
    setOwnerId(currentUserId ?? null)
    setTrafficLimitEnabled(false)
    setLimitValue('50')
    setLimitUnit('GB')
    setLimitPeriodDays('')
  }

  const closeForm = () => {
    onOpenChange(false)
    resetForm()
  }

  const toggleProtocol = (type: VpnType) => {
    setSelectedProtocols((prev) => (prev.includes(type) ? prev.filter((item) => item !== type) : [...prev, type]))
  }

  const applyAccessUntil = async (name: string, protocol: VpnType, dateValue: string) => {
    if (!isAdmin || !dateValue) return
    const iso = accessDateToIso(dateValue)
    if (!iso) {
      onWarning(`Клиент «${name}» создан, но дата доступа некорректна — задайте её в карточке`)
      return
    }
    try {
      await setClientAccessUntil(protocol, name, iso)
    } catch (err) {
      onWarning(
        err instanceof ApiError
          ? `Клиент создан, но срок доступа не сохранён (${protocolLabel(protocol)}): ${err.message}`
          : `Клиент «${name}» создан, но срок доступа не сохранён (${protocolLabel(protocol)})`,
      )
    }
  }

  const applyTrafficLimits = async (name: string, created: VpnType[]) => {
    if (!isAdmin || !trafficLimitEnabled || created.length === 0) return null
    const value = Number.parseFloat(limitValue)
    if (!Number.isFinite(value) || value <= 0) {
      return 'лимит трафика некорректный'
    }
    const period = limitPeriodDays ? Number.parseInt(limitPeriodDays, 10) : null
    if (period != null && ![1, 7, 30].includes(period)) {
      return 'период лимита: 1, 7 или 30 дней'
    }
    const { applied, failed } = await setProfileTrafficLimits(name, created, value, limitUnit, period)
    const failures = failed.map((item) => `${protocolLabel(item.protocol)}: ${item.message}`)
    if (applied.length === 0) {
      return `лимит трафика не применён (${failures.join('; ')})`
    }
    if (failures.length > 0) {
      return `лимит частично не применён (${failures.join('; ')})`
    }
    return null
  }

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault()
    if (submitting || haReplicaReadonly) return

    const trimmedName = clientName.trim()
    if (!trimmedName) {
      onError('Укажите имя клиента')
      return
    }
    if (!isValidClientName(trimmedName)) {
      onError(CLIENT_NAME_HINT)
      return
    }
    if (selectedProtocols.length === 0) {
      onError('Выберите хотя бы одну конфигурацию')
      return
    }
    if (
      isAdmin &&
      selectedProtocols.includes('openvpn') &&
      (!Number.isInteger(certDays) || certDays < 1 || certDays > 3650)
    ) {
      onError('Срок сертификата: от 1 до 3650 дней')
      return
    }
    if (isAdmin && trafficLimitEnabled) {
      const value = Number.parseFloat(limitValue)
      if (!Number.isFinite(value) || value <= 0) {
        onError('Укажите корректный лимит трафика')
        return
      }
      const period = limitPeriodDays ? Number.parseInt(limitPeriodDays, 10) : null
      if (period != null && ![1, 7, 30].includes(period)) {
        onError('Период лимита: 1, 7 или 30 дней')
        return
      }
    }

    const ordered = PROTOCOL_ORDER.filter((type) => selectedProtocols.includes(type))
    setFailure('')
    setSubmitting(true)
    const accessDateSnapshot = accessUntilDate
    const created: VpnType[] = []
    let lastHaWarning: string | undefined
    const haSyncTaskIds: string[] = []
    let trafficWarning: string | null = null

    try {
      await withProgress(
        async () => {
          for (const vpnType of ordered) {
            try {
              const result = await createConfig({
                client_name: trimmedName,
                vpn_type: vpnType,
                cert_expire_days: isAdmin && vpnType === 'openvpn' ? certDays : undefined,
                ttl: isAdmin && vpnType === 'amneziawg2' && awg2Ttl !== 'none' ? awg2Ttl : undefined,
                description: description || undefined,
                device: equipment.device || undefined,
                os: equipment.os || undefined,
                owner_id: isAdmin && ownerId ? ownerId : undefined,
              })
              created.push(vpnType)
              if (result.ha_replicate_warning) lastHaWarning = result.ha_replicate_warning
              if (result.ha_sync_task_id) haSyncTaskIds.push(result.ha_sync_task_id)
              await applyAccessUntil(trimmedName, vpnType, accessDateSnapshot)
            } catch (err) {
              if (created.length === 0) {
                throw err
              }
              const detail = err instanceof ApiError ? err.message : 'ошибка создания'
              setFailure(`${protocolLabel(vpnType)} — ${detail}`)
              break
            }
          }
          trafficWarning = await applyTrafficLimits(trimmedName, created)
          if (created.length === ordered.length) {
            closeForm()
          } else {
            setCompleted([...completed, ...created])
            setSelectedProtocols(ordered.filter((type) => !created.includes(type)))
          }
          await onCreated()
        },
        ordered.length > 1 ? `Создание профиля (${ordered.length} конф.)...` : 'Создание клиента...',
      )

      const limitNote =
        isAdmin && trafficLimitEnabled && !trafficWarning
          ? ` · лимит ${limitValue} ${limitUnit}${
              limitPeriodDays === '7'
                ? ' / 7 дн.'
                : limitPeriodDays === '30'
                  ? ' / мес'
                  : limitPeriodDays === '1'
                    ? ' / день'
                    : ''
            }`
          : ''
      if (created.length === ordered.length && created.length > 0) {
        onSuccess(
          created.length === 1
            ? `Клиент «${trimmedName}» создан (${protocolLabel(created[0])})${limitNote}`
            : `Профиль «${trimmedName}»: ${created.map(protocolLabel).join(', ')}${limitNote}`,
        )
      }
      if (trafficWarning) {
        onWarning(`Профиль создан, но ${trafficWarning}`)
      }
      if (lastHaWarning) onWarning(lastHaWarning)
      else if (haSyncTaskIds.length > 0) {
        ;(onInfo ?? onSuccess)('HA-синхронизация запущена в фоне')
      }
      for (const taskId of haSyncTaskIds) {
        trackBackgroundTask(taskId, {
          onError: (_task, message) => onWarning(`Клиент создан, но на реплики не скопирован: ${message}`),
        })
      }
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Ошибка создания клиента'
      if (completed.length) setFailure(message)
      else onError(message)
    } finally {
      setSubmitting(false)
    }
  }

  const createLabel = selectedProtocols.length > 1 ? `Создать · ${selectedProtocols.length}` : 'Создать'

  const showOpenVpnOpts = selectedProtocols.includes('openvpn')
  const showAwg2Opts = selectedProtocols.includes('amneziawg2')

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !submitting) closeForm()
      }}
    >
      <DialogContent className="relay-create">
        <div className="ra-head">
          <span className="ra-symbol">
            <UserPlus size={23} />
          </span>
          <div>
            <div className="ra-title">
              <DialogTitle>Новый клиент</DialogTitle>
            </div>
            <DialogDescription>Один профиль для выбранных протоколов</DialogDescription>
          </div>
        </div>
        <form noValidate onSubmit={(e) => void handleCreate(e)}>
          <div className="rc-scroll">
            {completed.length > 0 && (
              <div role="alert" tabIndex={-1} ref={failureRef} className="rc-partial">
                <strong>Уже создано · {completed.map(protocolLabel).join(', ')}</strong>
                {failure && <span>{failure}</span>}
                <small>Повторная отправка затронет только выбранные ниже протоколы.</small>
              </div>
            )}
            <div className="rc-fields">
              <div>
                <Label htmlFor="createClientName">Имя профиля</Label>
                <Input
                  id="createClientName"
                  value={clientName}
                  onChange={(e) => setClientName(e.target.value)}
                  placeholder="ivan"
                  disabled={submitting || completed.length > 0}
                  autoFocus
                  aria-describedby="rc-hint"
                />
                <small id="rc-hint">До 32 символов · латиница, цифры, _ и -</small>
              </div>
              {isAdmin && (
                <OwnerPicker
                  users={panelUsers}
                  value={ownerId}
                  change={setOwnerId}
                  disabled={submitting || completed.length > 0}
                />
              )}
            </div>
            <div>
              <Label htmlFor="createDescription">
                Описание <small>необязательно</small>
              </Label>
              <Input
                id="createDescription"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Например, рабочий ноутбук"
                disabled={submitting}
              />
            </div>
            <DeviceFields value={equipment} change={setEquipment} disabled={submitting} />
            <fieldset>
              <legend>
                Протоколы <small>можно выбрать несколько</small>
              </legend>
              <div className="rc-options">
                {availableProtocols.map((type) => {
                  const checked = selectedProtocols.includes(type)
                  const Icon = type === 'openvpn' ? Cable : type === 'wireguard' ? Shield : Layers
                  return (
                    <button
                      key={type}
                      type="button"
                      disabled={submitting || completed.includes(type)}
                      onClick={() => toggleProtocol(type)}
                      aria-pressed={checked}
                    >
                      <Icon size={19} />
                      <span>
                        {protocolLabel(type)}
                        {completed.includes(type) && <small className="block">Создано</small>}
                      </span>
                      <i>{checked && <Check size={12} strokeWidth={3} />}</i>
                    </button>
                  )
                })}
              </div>
              {showAwg2MissingHint && <small>На узле нет AWG 2.0</small>}
              {availableProtocols.length === 0 && <p>Нет доступных протоколов на этом узле.</p>}
            </fieldset>
            {isAdmin && (
              <>
                <div className="rc-fields rc-terms">
                  {showOpenVpnOpts && (
                    <div>
                      <Label htmlFor="createCertDays">Сертификат OpenVPN</Label>
                      <div className="rc-days">
                        <Input
                          id="createCertDays"
                          type="number"
                          min={1}
                          max={3650}
                          value={certDays}
                          onChange={(e) => setCertDays(Number(e.target.value))}
                          disabled={submitting}
                        />
                        <span>дн.</span>
                      </div>
                    </div>
                  )}
                  {showAwg2Opts && (
                    <div>
                      <Label htmlFor="createAwg2Ttl">Срок AWG 2.0</Label>
                      <Select value={awg2Ttl} onValueChange={setAwg2Ttl} disabled={submitting}>
                        <SelectTrigger id="createAwg2Ttl">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {AWG2_TTL_OPTIONS.map((o) => (
                            <SelectItem key={o.value} value={o.value}>
                              {
                                {
                                  none: 'Без срока',
                                  '30m': '30 минут',
                                  '2h': '2 часа',
                                  '6h': '6 часов',
                                  '7d': '7 дней',
                                }[o.value]
                              }
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  )}
                  <div>
                    <Label htmlFor="createAccessUntil">Доступ до</Label>
                    <DatePickerField
                      id="createAccessUntil"
                      value={accessUntilDate}
                      onChange={setAccessUntilDate}
                      disabled={submitting}
                      fromDate={panelToday()}
                    />
                  </div>
                </div>
                <div className="rc-limit">
                  <label>
                    <Gauge size={19} />
                    <span>
                      Лимит трафика<small>Для всех выбранных протоколов</small>
                    </span>
                    <input
                      type="checkbox"
                      role="switch"
                      aria-label="Лимит трафика"
                      checked={trafficLimitEnabled}
                      onChange={(e) => setTrafficLimitEnabled(e.target.checked)}
                      disabled={submitting}
                    />
                  </label>
                  {trafficLimitEnabled && (
                    <div className="rc-fields">
                      <div>
                        <Label htmlFor="createTrafficLimit">Объём</Label>
                        <div className="rc-amount">
                          <Input
                            id="createTrafficLimit"
                            type="number"
                            min={0.01}
                            step="any"
                            value={limitValue}
                            onChange={(e) => setLimitValue(e.target.value)}
                            disabled={submitting}
                          />
                          <select
                            aria-label="Единица лимита"
                            value={limitUnit}
                            onChange={(e) => setLimitUnit(e.target.value)}
                            disabled={submitting}
                          >
                            <option value="MB">МБ</option>
                            <option value="GB">ГБ</option>
                            <option value="TB">ТБ</option>
                          </select>
                        </div>
                      </div>
                      <div>
                        <Label htmlFor="createTrafficPeriod">Сброс счётчика</Label>
                        <select
                          id="createTrafficPeriod"
                          value={limitPeriodDays}
                          onChange={(e) => setLimitPeriodDays(e.target.value)}
                          disabled={submitting}
                        >
                          <option value="">Без сброса</option>
                          <option value="1">Каждый день</option>
                          <option value="7">Каждый понедельник</option>
                          <option value="30">Каждый месяц</option>
                        </select>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
          <footer>
            <Button type="button" variant="ghost" onClick={closeForm} disabled={submitting}>
              {completed.length ? 'Закрыть' : 'Отмена'}
            </Button>
            <Button type="submit" disabled={submitting || haReplicaReadonly || !selectedProtocols.length}>
              {submitting ? (
                <>
                  <Loader2 size={16} className="animate-spin" />
                  Создание…
                </>
              ) : (
                <>
                  <Plus size={16} />
                  {createLabel}
                </>
              )}
            </Button>
          </footer>
        </form>
      </DialogContent>
    </Dialog>
  )
}
