import { useEffect, useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { Copy, Globe, KeyRound, Loader2, Settings2, Smartphone, Ticket, Trash2, Users } from 'lucide-react'
import {
  ApiError,
  getPortalPublishStatus,
  getSecuritySettings,
  updateSecuritySettings,
} from '@/api/client'
import UnlockCodeCreateDialog from '@/components/dashboard/UnlockCodeCreateDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { DOCS } from '@/lib/docsUrls'
import Spinner from '@/components/ui/Spinner'
import './SubscriptionPage.css'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { copyText } from '@/lib/clipboard'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import {
  isUnlockCodeExhausted,
  unlockCodeRedeemedCount,
  unlockCodeStatusLabel,
} from '@/lib/unlockCodeStatus'
import { unlockCodeRevokeConfirm } from '@/lib/unlockCodeConfirm'
import { protocolLabel } from '@/lib/vpnTypes'
import type { PortalPublishStatus, UnlockCodeRecord } from '@/types'
import { getUnlockCodes, revokeUnlockCode, type UnlockCodeProtocol } from '@/api/unlockCodes'

type SubscriptionPageProps = {
  /** Внутри вкладки «Портал и коды»: без своего заголовка и внешних отступов страницы. */
  embedded?: boolean
}

function LoadError({ title, text, onRetry }: { title: string; text: string; onRetry: () => void }) {
  return (
    <SettingsAlert variant="danger" title={title}>
      <p>{text}</p>
      <Button type="button" variant="outline" size="sm" className="mt-2" onClick={onRetry}>
        Повторить
      </Button>
    </SettingsAlert>
  )
}

export default function SubscriptionPage({ embedded = false }: SubscriptionPageProps) {
  const { success, error: notifyError } = useNotifications()
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const { confirm, dialogProps } = useConfirmDialog()
  const { isEnabled, isSettingsTabEnabled } = useFeatureModules()
  const domainSettingsEnabled = isSettingsTabEnabled('vpn_network')
  const clientPortalEnabled = isEnabled('client_portal')
  const unlockCodesEnabled = isEnabled('unlock_codes')
  const openvpnEnabled = isEnabled('openvpn')
  const wireguardEnabled = isEnabled('wireguard') || isEnabled('amneziawg')
  const awg2Enabled = isEnabled('awg2')

  const [portalStatus, setPortalStatus] = useState<PortalPublishStatus | null>(null)
  const [loading, setLoading] = useState(clientPortalEnabled)
  const [portalError, setPortalError] = useState<string | null>(null)
  const [codesError, setCodesError] = useState<string | null>(null)
  const [portalReload, setPortalReload] = useState(0)
  const [settingsReload, setSettingsReload] = useState(0)
  const [codesReload, setCodesReload] = useState(0)
  const [unlockCodes, setUnlockCodes] = useState<UnlockCodeRecord[]>([])
  const [unlockCodesLoading, setUnlockCodesLoading] = useState(false)
  const [unlockCodesBusyId, setUnlockCodesBusyId] = useState<number | null>(null)
  const [unlockCreateOpen, setUnlockCreateOpen] = useState(false)
  const [savedDays, setSavedDays] = useState<number | null>(null)
  const [ttlInput, setTtlInput] = useState('')
  const [linkTtlLoaded, setLinkTtlLoaded] = useState(false)
  const [linkTtlError, setLinkTtlError] = useState<string | null>(null)
  const [linkTtlSaving, setLinkTtlSaving] = useState(false)

  useEffect(() => {
    if (!isAdmin || !clientPortalEnabled) {
      setPortalStatus(null)
      setLoading(false)
      return
    }
    let cancelled = false
    setLoading(true)
    setPortalError(null)
    void getPortalPublishStatus()
      .then((status) => {
        if (!cancelled) setPortalStatus(status)
      })
      .catch((err) => {
        if (cancelled) return
        setPortalStatus(null)
        setPortalError(err instanceof ApiError ? err.message : 'Сервер не ответил')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [clientPortalEnabled, isAdmin, portalReload])

  useEffect(() => {
    if (!isAdmin || !clientPortalEnabled) {
      setLinkTtlLoaded(false)
      setLinkTtlError(null)
      return
    }
    let cancelled = false
    setLinkTtlLoaded(false)
    setLinkTtlError(null)
    void getSecuritySettings()
      .then((settings) => {
        if (cancelled) return
        setSavedDays(settings.portal_link_ttl_days)
        setTtlInput(String(settings.portal_link_ttl_days))
        setLinkTtlLoaded(true)
      })
      .catch((err) => {
        if (cancelled) return
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки настроек портала'
        setLinkTtlError(message)
        notifyError(message)
      })
    return () => {
      cancelled = true
    }
  }, [clientPortalEnabled, isAdmin, notifyError, settingsReload])

  useEffect(() => {
    if (!isAdmin || !unlockCodesEnabled) {
      setUnlockCodes([])
      setUnlockCodesLoading(false)
      return
    }
    let cancelled = false
    setUnlockCodesLoading(true)
    setCodesError(null)
    void getUnlockCodes({ includeRevoked: true })
      .then((codes) => {
        if (!cancelled) setUnlockCodes(codes)
      })
      .catch((err) => {
        if (cancelled) return
        setCodesError(err instanceof ApiError ? err.message : 'Сервер не ответил')
      })
      .finally(() => {
        if (!cancelled) setUnlockCodesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin, codesReload, unlockCodesEnabled])

  const availableUnlockProtocols: UnlockCodeProtocol[] = []
  if (openvpnEnabled) availableUnlockProtocols.push('openvpn')
  if (wireguardEnabled) availableUnlockProtocols.push('wireguard')
  if (awg2Enabled) availableUnlockProtocols.push('amneziawg2')

  const copyCode = async (code: string) => {
    if (await copyText(code)) success('Ключ скопирован')
    else notifyError('Не удалось скопировать ключ')
  }

  const refreshUnlockCodes = () => setCodesReload((key) => key + 1)

  const handleRevokeUnlockCode = async (code: UnlockCodeRecord) => {
    setUnlockCodesBusyId(code.id)
    try {
      await revokeUnlockCode(code.id)
      success('Ключ отозван')
      refreshUnlockCodes()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось отозвать ключ')
    } finally {
      setUnlockCodesBusyId(null)
    }
  }

  const confirmRevokeUnlockCode = (code: UnlockCodeRecord) => {
    confirm({
      ...unlockCodeRevokeConfirm(code.code),
      destructive: true,
      onConfirm: () => handleRevokeUnlockCode(code),
    })
  }

  // Только явный ноль делает ссылку бессрочной. Пустое поле сохранять нельзя.
  const linkTtlDays = Number(ttlInput)
  const ttlValid = ttlInput.trim() !== '' && Number.isInteger(linkTtlDays) && linkTtlDays >= 0 && linkTtlDays <= 3650
  const canSaveTtl = linkTtlLoaded && !linkTtlSaving && ttlValid && linkTtlDays !== savedDays

  const saveLinkTtl = async () => {
    if (!canSaveTtl) return
    setLinkTtlSaving(true)
    try {
      const updated = await updateSecuritySettings({ portal_link_ttl_days: linkTtlDays })
      setSavedDays(updated.portal_link_ttl_days)
      setTtlInput(String(updated.portal_link_ttl_days))
      success('Срок жизни ссылки портала сохранён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить срок жизни ссылки')
    } finally {
      setLinkTtlSaving(false)
    }
  }

  const portalModeBlocked = portalStatus?.portal_mode_supported === false
  const portalAccessUrl = portalStatus?.portal_access_url ?? ''
  if (!isAdmin) return embedded ? null : <Navigate to="/" replace />

  return (
    <div className="rl-portal">
      {!embedded && (
        <PageSectionHeader
          icon={Ticket}
          title="Портал и коды"
          description="Клиентский портал и ключи продления"
          docsHref={DOCS.subscription}
        />
      )}

      {clientPortalEnabled && (
        <section className="rl-site">
          <div className="rl-heading">
            <h2><Globe aria-hidden />Клиентский портал</h2>
            {portalStatus && !loading && !portalError && (
              <span className="rl-status" data-on={portalStatus.portal_ready}>
                {portalStatus.portal_ready ? 'Готов' : 'Нужна настройка'}
              </span>
            )}
          </div>
          {loading ? (
            <Spinner label="Загрузка портала…" className="py-8" />
          ) : portalError ? (
            <LoadError
              title="Не удалось загрузить состояние портала"
              text={portalError}
              onRetry={() => setPortalReload((key) => key + 1)}
            />
          ) : portalStatus && (
            <>
              {portalModeBlocked && (
                <SettingsAlert variant="warning" title="Портал недоступен в текущем режиме">
                  {portalStatus.portal_mode_block_reason || 'Клиентский портал доступен только при публикации через Nginx.'}
                </SettingsAlert>
              )}
              <div className="rl-pair">
                <div>
                  <h3>Адрес портала</h3>
                  <strong>{portalStatus.portal_domain || 'Домен не задан'}</strong>
                  <p>
                    {portalAccessUrl || 'Адрес не настроен'}
                    {portalStatus.active_publish_mode && ` · ${portalStatus.active_publish_mode}`}
                  </p>
                  {portalStatus.dns_hint && <p>{portalStatus.dns_hint}</p>}
                  <div className="rl-buttons">
                    {domainSettingsEnabled && (
                      <Link to="/settings/vpn_network"><Settings2 aria-hidden />Настроить домен</Link>
                    )}
                    {isEnabled('user_provisioning') && (
                      <Link to="/users"><Users aria-hidden />К абонентам</Link>
                    )}
                    {isEnabled('qr_downloads') && (
                      <Link to="/settings/config_delivery?part=apps"><Smartphone aria-hidden />Приложения</Link>
                    )}
                  </div>
                </div>
                <div>
                  <Label htmlFor="portal-link-ttl">Срок жизни ссылки на профиль</Label>
                  <p id="portal-link-hint">0 дней — без ограничения. Личная ссылка абонента постоянная.</p>
                  <form className="rl-buttons" onSubmit={(event) => {
                    event.preventDefault()
                    void saveLinkTtl()
                  }}>
                    <Input
                      id="portal-link-ttl"
                      type="number"
                      min={0}
                      max={3650}
                      required
                      value={ttlInput}
                      disabled={!linkTtlLoaded || linkTtlSaving}
                      aria-invalid={linkTtlLoaded && !ttlValid}
                      aria-describedby={linkTtlLoaded && !ttlValid ? 'portal-link-error' : 'portal-link-hint'}
                      onChange={(event) => setTtlInput(event.target.value)}
                    />
                    <span>дней</span>
                    <Button type="submit" disabled={!canSaveTtl}>
                      {linkTtlSaving ? 'Сохранение…' : 'Сохранить'}
                    </Button>
                  </form>
                  {linkTtlLoaded && !ttlValid && (
                    <p role="alert" id="portal-link-error">Введите целое число от 0 до 3650.</p>
                  )}
                </div>
              </div>
              {linkTtlError && (
                <LoadError
                  title="Не удалось загрузить срок жизни ссылки"
                  text={linkTtlError}
                  onRetry={() => setSettingsReload((key) => key + 1)}
                />
              )}
              {portalStatus.warnings.length > 0 && (
                <SettingsAlert variant="warning">
                  {portalStatus.warnings.map((warning) => <div key={warning}>{warning}</div>)}
                </SettingsAlert>
              )}
            </>
          )}
        </section>
      )}

      {unlockCodesEnabled && (
        <section className="rl-keys">
          <div className="rl-heading">
            <h2>
              <KeyRound aria-hidden />Ключи продления
              {!unlockCodesLoading && !codesError && <small>{unlockCodes.length}</small>}
            </h2>
            {availableUnlockProtocols.length > 0 && (
              <Button type="button" onClick={() => setUnlockCreateOpen(true)}>Создать ключ</Button>
            )}
          </div>
          {availableUnlockProtocols.length === 0 ? (
            <p>Включите хотя бы один VPN-протокол, чтобы создавать ключи.</p>
          ) : (
            <p>Один клиент может активировать ключ на каждом узле только один раз.</p>
          )}
          {unlockCodesLoading ? (
            <Spinner label="Загрузка ключей…" className="py-8" />
          ) : codesError ? (
            <LoadError title="Не удалось загрузить ключи" text={codesError} onRetry={refreshUnlockCodes} />
          ) : unlockCodes.length === 0 ? (
            <div className="rounded-xl border border-dashed py-8 text-center text-muted-foreground">
              Ключей продления пока нет.
            </div>
          ) : (
            <div className="rl-list">
              {unlockCodes.map((code) => {
                const redeemed = unlockCodeRedeemedCount(code)
                const exhausted = isUnlockCodeExhausted(code)
                const expires = parseTimestamp(code.code_expires_at)
                const expired = expires != null && expires.getTime() <= Date.now()
                const usable = !code.revoked_at && !exhausted && !expired
                const status = expired && !code.revoked_at && !exhausted
                  ? 'Истёк'
                  : unlockCodeStatusLabel(code) ?? 'Активен'
                const owner = code.target_user_id
                  ? code.target_user_name || `Абонент #${code.target_user_id}`
                  : code.allowed_client_names?.join(', ') || 'Любой клиент'
                return (
                  <div className="rl-row" key={code.id}>
                    <details>
                      <summary>
                        <span><b>{code.code}</b><small>{owner}</small></span>
                        <span>
                          {code.grant_days} дн.
                          <small>{code.mode === 'multi' ? 'Многоразовый' : 'Одноразовый'}</small>
                        </span>
                        <span>{redeemed} / {code.max_redemptions}<small>Активации</small></span>
                        <span className="rl-status" data-on={usable}>{status}</span>
                      </summary>
                      <div className="rl-more">
                        <p>{code.protocols.map(protocolLabel).join(' · ') || 'Все протоколы'}</p>
                        <p>
                          Создан {formatDateTime(code.created_at)} ·{' '}
                          {code.code_expires_at
                            ? `${expired ? 'Истёк' : 'Истекает'} ${formatDateTime(code.code_expires_at)}`
                            : 'Без срока действия'}
                        </p>
                        {code.revoked_at && <p>Отозван {formatDateTime(code.revoked_at)}</p>}
                        {code.redemptions?.map((item) => (
                          <p key={item.id}>
                            {[item.client_name, item.node_name, item.redeemed_at && formatDateTime(item.redeemed_at)]
                              .filter(Boolean).join(' · ')}
                          </p>
                        ))}
                      </div>
                    </details>
                    <div className="rl-actions">
                      {usable && (
                        <button
                          type="button"
                          title="Копировать"
                          aria-label={`Копировать ${code.code}`}
                          onClick={() => void copyCode(code.code)}
                        >
                          <Copy aria-hidden />
                        </button>
                      )}
                      <button
                        type="button"
                        title="Отозвать"
                        aria-label={`Отозвать ${code.code}`}
                        disabled={!!code.revoked_at || unlockCodesBusyId != null}
                        onClick={() => confirmRevokeUnlockCode(code)}
                      >
                        {unlockCodesBusyId === code.id
                          ? <Loader2 className="animate-spin" aria-hidden />
                          : <Trash2 aria-hidden />}
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>
      )}

      {!clientPortalEnabled && !unlockCodesEnabled && (
        <section>
          <h2>Модули отключены</h2>
          <p>Включите «Клиентский портал» или «Ключи продления» в настройках панели.</p>
        </section>
      )}

      {unlockCodesEnabled && availableUnlockProtocols.length > 0 && (
        <UnlockCodeCreateDialog
          open={unlockCreateOpen}
          onOpenChange={setUnlockCreateOpen}
          initialProtocols={availableUnlockProtocols}
          availableProtocols={availableUnlockProtocols}
          onCreated={refreshUnlockCodes}
        />
      )}

      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
