import { useState } from 'react'
import { AlertTriangle, ArrowRight, CheckCircle2, ChevronDown, Cloud, Lock, Monitor, RefreshCw, Server, Workflow } from 'lucide-react'
import { ApiError, runSiteDiagnostics } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Switch } from '@/components/ui/switch'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { isValidAccessPath, normalizeAccessPathInput } from '@/lib/panelBase'
import { formatAzVpnHostConflictMessage, panelDomainConflictsAzHosts, PUBLISH_CONFIRM_NOTICE } from './publishWizardUi'
import type { SiteDiagnosticsReport, VpnNetworkDomainSslStatus, VpnNetworkPortStatus, VpnNetworkPublishMode, VpnNetworkSettings } from '@/types'

const modes = [['nginx','Nginx'], ['uvicorn','Uvicorn · HTTPS'], ['http','Прямой HTTP']]
const certificates = [['le','Letʼs Encrypt'], ['custom','Свой сертификат'], ['selfsigned','Самоподписанный']]
const presets = [
  ['Свой домен','Без пути · Nginx и Letʼs Encrypt'],
  ['Существующий сайт','Отдельный путь на сайте'],
  ['Динамический IP','DuckDNS или No-IP'],
  ['Через Cloudflare','Настроить проксирование'],
  ['Ручная настройка','Выбрать способ и порты'],
]
const hostOk = (host: string) => host.length <= 253 && host.includes('.') &&
  host.split('.').every(part => /^(?!-)[a-z0-9-]{1,63}(?<!-)$/i.test(part))

type PublishAccessWizardProps = {
  navigate: (tab: string) => void
  reset: () => void
  dirty: boolean
  cf: boolean
  settings: VpnNetworkSettings
  publishModes: VpnNetworkPublishMode[]
  selectedMode: string
  onSelectMode: (modeKey: string) => void
  selectedModeInfo?: VpnNetworkPublishMode
  backendPort: string
  onBackendPortChange: (value: string) => void
  domain: string
  onDomainChange: (value: string) => void
  email: string
  onEmailChange: (value: string) => void
  httpsPublicPort: string
  onHttpsPublicPortChange: (value: string) => void
  httpAcmePort: string
  onHttpAcmePortChange: (value: string) => void
  sslCert: string
  onSslCertChange: (value: string) => void
  sslKey: string
  onSslKeyChange: (value: string) => void
  pathEnabled: boolean
  onPathEnabledChange: (enabled: boolean) => void
  accessPath: string
  onAccessPathChange: (value: string) => void
  onAccessPathBlur: () => void
  nginxSubpathIntegrate: boolean
  onIntegrateChange: (checked: boolean) => void
  portStatuses: Record<string, VpnNetworkPortStatus | null>
  domainSslStatus: VpnNetworkDomainSslStatus | null
  previewAccessUrl?: string
  uvicornWarnings: string[]
  publishing: boolean
  onPublish: () => void
  showLetsEncryptEmail: boolean
  showSslPaths: boolean
  showAccessPathField: boolean
  showStatusOpenVpnIntegrate: boolean
  showGenericSubpathIntegrate: boolean
  onPickSslSuggestion: (cert: string, key: string) => void
  clientPortalEnabled?: boolean
  configurePortal?: boolean
  onConfigurePortalChange?: (checked: boolean) => void
  portalDomain?: string
  onPortalDomainChange?: (value: string) => void
  suggestedPortalDomain?: string
}

export default function PublishAccessWizard({
  settings, navigate, reset, dirty, cf,
  publishModes,
  selectedMode,
  onSelectMode,
  selectedModeInfo,
  backendPort,
  onBackendPortChange,
  domain,
  onDomainChange,
  email,
  onEmailChange,
  httpsPublicPort,
  onHttpsPublicPortChange,
  httpAcmePort,
  onHttpAcmePortChange,
  sslCert,
  onSslCertChange,
  sslKey,
  onSslKeyChange,
  pathEnabled,
  onPathEnabledChange,
  accessPath,
  onAccessPathChange,
  onAccessPathBlur,
  nginxSubpathIntegrate,
  onIntegrateChange,
  portStatuses,
  domainSslStatus,
  previewAccessUrl,
  uvicornWarnings,
  publishing,
  onPublish,
  showLetsEncryptEmail,
  showSslPaths,
  showAccessPathField,
  showStatusOpenVpnIntegrate,
  showGenericSubpathIntegrate,
  onPickSslSuggestion,
  clientPortalEnabled = false,
  configurePortal = false,
  onConfigurePortalChange,
  portalDomain = '',
  onPortalDomainChange,
  suggestedPortalDomain = '',
}: PublishAccessWizardProps) {
  const { isEnabled } = useFeatureModules()
  const [modal, show] = useState<'setup'|'check'|null>(null)
  const [report, setReport] = useState<SiteDiagnosticsReport>()
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  const [advanced, expand] = useState(false)
  const [stack, cert] = selectedMode.split('_')
  const nginx = stack === 'nginx'
  const tls = stack !== 'http'
  const hasShared = showStatusOpenVpnIntegrate || showGenericSubpathIntegrate
  const host = domain.trim()
  const reserved = [...(settings.az_vpn_hosts || []), ...(domainSslStatus?.az_vpn_hosts || [])]
  const ports = nginx ? [backendPort, httpsPublicPort, httpAcmePort] : [backendPort]
  const badPorts = ports.some(value => !/^\d+$/.test(value) || +value < 1 || +value > 65535)
    || new Set(ports.map(Number)).size !== ports.length
  const problem = !selectedModeInfo ? 'Выберите доступный способ публикации.'
    : tls && (selectedModeInfo.requires_domain || host) && (!hostOk(host) || (cert === 'le' && /^[.0-9]+$/.test(host)))
      ? 'Введите домен без протокола, пути и порта.'
    : tls && (domainSslStatus?.az_vpn_host_conflict || panelDomainConflictsAzHosts(host, reserved))
      ? formatAzVpnHostConflictMessage(host, reserved, domainSslStatus?.az_vpn_conflict_message)
    : nginx && pathEnabled && (!isValidAccessPath(accessPath) || !normalizeAccessPathInput(accessPath))
      ? 'Введите путь, например /admin, или выберите «Только домен».'
    : nginx && domainSslStatus?.shared_domain_status_openvpn && !pathEnabled ? 'Для StatusOpenVPN нужен отдельный путь.'
    : badPorts ? 'Порты должны различаться и быть в диапазоне от 1 до 65535.'
    : showSslPaths && (!sslKey.trim() || !sslCert.trim()) ? 'Укажите сертификат и приватный ключ.'
    : showLetsEncryptEmail && email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) ? 'Проверьте почту.'
    : clientPortalEnabled && configurePortal && (!hostOk(portalDomain.trim()) || portalDomain.trim().toLowerCase() === host.toLowerCase())
      ? 'Для портала укажите отдельный домен.' : ''
  const portChecks = [
    ['backend', nginx ? 'Приложение' : tls ? 'HTTPS' : 'HTTP', backendPort],
    ...(nginx ? [['nginx_https','HTTPS',httpsPublicPort], ['nginx_http','HTTP',httpAcmePort]] : []),
  ]
  const path = [
    { label:'Браузер', Icon:Monitor, warn:!tls },
    ...(nginx && cf ? [{ label:'Cloudflare', Icon:Cloud, warn:false }] : []),
    {label:nginx ? 'Nginx' : 'Uvicorn', Icon:Server, warn:nginx && settings.nginx_installed === false},
    {label:'Панель', Icon:Workflow, warn:!!problem},
  ]
  const modeExists = (key:string) => publishModes.some(m => m.key === key)
  function preset(index:number) {
    show(null)
    if (index === 2 || index === 3) return navigate(index === 2 ? 'ddns' : 'cloudflare')
    if (index === 4) return expand(true)
    onSelectMode('nginx_le')
    onPathEnabledChange(index === 1)
    onIntegrateChange(index === 1)
  }
  async function check() {
    show('check')
    setChecking(true)
    setReport(undefined)
    setError('')
    try { setReport(await runSiteDiagnostics()) }
    catch (err) { setError(err instanceof ApiError ? err.message : 'Не удалось проверить сайт') }
    finally { setChecking(false) }
  }
  return <>
    <section className="pd-flow">
      <div><h2><Workflow/>{dirty ? 'Будущий маршрут' : 'Маршрут подключения'}</h2>
        <button onClick={() => show('setup')}>Выбрать сценарий <ArrowRight size={15}/></button>
      </div>
      <div className="pd-route">{path.map(({label,Icon,warn}) => <div key={label} data-warning={warn}>
        <Icon size={17}/>{label}{warn ? <AlertTriangle size={14}/> : <CheckCircle2 size={14}/>}
      </div>)}</div>
    </section>
    <div className="pd-grid"><div className="pd-main"><section>
      <h2><Server/>Способ публикации</h2>
      <div className="pd-seg">{modes.map(([id,label]) => {
        const key = id === 'http' ? 'http_direct' : id+'_'+(tls ? cert : 'le')
        const next = modeExists(key) ? key : publishModes.find(m => m.key.startsWith(id+'_'))?.key
        return <button key={id} disabled={!next} aria-pressed={id === stack} onClick={() => next && onSelectMode(next)}>{label}</button>
      })}</div>
      <div className="pd-address">
        {showAccessPathField && <div role="group" aria-label="Адрес панели" className="pd-seg">
          <button aria-pressed={!pathEnabled} onClick={() => onPathEnabledChange(false)}>Только домен</button>
          <button aria-pressed={pathEnabled} onClick={() => onPathEnabledChange(true)}>Домен с путём</button>
        </div>}
        <div className={nginx && !pathEnabled ? '' : 'pd-fields'}>
          {tls ? <label className="pd-field">Домен панели<input value={domain} placeholder="panel.example.com" onChange={e => onDomainChange(e.target.value)}/></label>
            : <label className="pd-field">IP сервера<input readOnly value={settings.server_primary_ip || 'Не определён'}/></label>}
          {nginx ? pathEnabled && <label className="pd-field">Путь к панели<input value={accessPath} onBlur={onAccessPathBlur} onChange={e => onAccessPathChange(e.target.value)} placeholder="/admin"/></label>
            : <label className="pd-field">Порт {tls ? 'HTTPS':'HTTP'}<input inputMode="numeric" value={backendPort} onChange={e => onBackendPortChange(e.target.value)}/></label>}
        </div>
        {!problem && previewAccessUrl && <small aria-live="polite">Панель откроется по адресу <b>{previewAccessUrl}</b></small>}
        {nginx && <>
          {(domainSslStatus?.shared_domain_status_openvpn || domainSslStatus?.shared_domain_foreign_vhost) &&
            <div className="pd-info"><b>{domainSslStatus.shared_domain_status_openvpn ? 'Обнаружен StatusOpenVPN' : 'Домен уже используется'}</b>
              <small>Главная страница занята сайтом. Для панели укажите отдельный путь.</small>
              {!pathEnabled && <button onClick={() => {onPathEnabledChange(true); onIntegrateChange(true)}}>Использовать существующий сайт</button>}
            </div>}
          {hasShared && <div className="pd-toggle"><div><b>{showStatusOpenVpnIntegrate ? 'Интеграция со StatusOpenVPN' : 'Встроить в конфигурацию Nginx'}</b>
            <small>{nginxSubpathIntegrate ? 'Панель добавится к существующему сайту.' : 'Файл конфигурации потребуется подключить вручную.'}</small></div>
            <Switch aria-label="Встроить в конфигурацию Nginx" checked={nginxSubpathIntegrate} onCheckedChange={onIntegrateChange}/></div>}
          {settings.nginx_installed === false && <p className="pd-info">Nginx не установлен. Проверьте план перед публикацией.</p>}
        </>}
      </div>
      {tls && <>
        <h2><Lock/>Сертификат</h2>
        <div className="pd-seg" data-choice="ssl">{certificates.map(([id,label]) =>
          <button key={id} aria-pressed={cert===id} disabled={!modeExists(stack+'_'+id)} onClick={() => onSelectMode(stack+'_'+id)}>{label}</button>)}</div>
        {showLetsEncryptEmail && <>
          {domainSslStatus?.has_letsencrypt && <p className="pd-info">Найден сертификат Letʼs Encrypt для {host}.</p>}
          <label className="pd-field">Почта для уведомлений · необязательно<input type="email" value={email} onChange={e => onEmailChange(e.target.value)}/></label>
        </>}
        {showSslPaths && <>
          {!!settings.ssl_cert_suggestions?.length && <label className="pd-field">Найденные сертификаты
            <select value={settings.ssl_cert_suggestions.find(s => s.cert===sslCert && s.key===sslKey)?.cert || ''} onChange={e => {
              const option = settings.ssl_cert_suggestions?.find(s => s.cert === e.target.value)
              if (option) onPickSslSuggestion(option.cert,option.key)
            }}><option value="" disabled>Выберите сертификат</option>{settings.ssl_cert_suggestions.map(s => <option key={s.cert} value={s.cert}>{s.label}</option>)}</select>
          </label>}
          <label className="pd-field">Сертификат<input value={sslCert} onChange={e => onSslCertChange(e.target.value)}/></label>
          <label className="pd-field">Приватный ключ<input value={sslKey} onChange={e => onSslKeyChange(e.target.value)}/></label>
        </>}
      </>}
      {selectedModeInfo?.warning && <p className="pd-warn">{selectedModeInfo.warning}</p>}
      {!nginx && uvicornWarnings.map(w => <p className="pd-warn" key={w}>{w}</p>)}
      {nginx && <details open={advanced || badPorts} onToggle={e => expand(e.currentTarget.open)}>
        <summary>Дополнительные настройки · порты</summary>
        <div className="pd-fields ports">{portChecks.map(([id,title,value],idx) =>
          <label className="pd-field" key={id}>{title}<input inputMode="numeric" value={value}
            onChange={e => [onBackendPortChange,onHttpsPublicPortChange,onHttpAcmePortChange][idx](e.target.value)}/></label>)}</div>
      </details>}
      {clientPortalEnabled && <>
        <div className="pd-toggle"><div><b>Настроить клиентский портал</b><small>Отдельный сайт для выдачи профилей. Если выключено, оставим портал без изменений.</small></div>
          <Switch aria-label="Настроить клиентский портал" checked={configurePortal} onCheckedChange={onConfigurePortalChange}/></div>
        {configurePortal && <>
          <label className="pd-field">Домен портала<input value={portalDomain} onChange={e => onPortalDomainChange?.(e.target.value)}/></label>
          {suggestedPortalDomain && suggestedPortalDomain !== portalDomain && <button className="pd-suggest" onClick={() => onPortalDomainChange?.(suggestedPortalDomain)}>Подставить {suggestedPortalDomain}</button>}
          <small>{settings.portal_dns_hint || 'Создайте отдельную запись DNS для портала.'}</small>
          {showSslPaths && <small>Проверьте, что сертификат покрывает оба домена.</small>}
          {!nginx && <p className="pd-warn">Готовность портала подтверждается только для Nginx.</p>}
        </>}
      </>}
    </section></div>
    <aside className="pd-side">
      <section><small>Предпросмотр адреса</small><strong>{problem || previewAccessUrl || 'Адрес не определён'}</strong>
        <p className="pd-info">{PUBLISH_CONFIRM_NOTICE}</p>
        <div className="pd-checks">{portChecks.map(([key,title,value]) => {
          const info = portStatuses[key]?.port === +value ? portStatuses[key] : null
          return <details key={key}><summary data-warning={info?.status==='other'} data-pending={!info || info.status==='unknown'}>
            <i/>{title} · {value}<b>{info ? ({free:'Свободен',nginx:'Nginx',panel:'Панель',other:'Занят',unknown:'Неизвестно'})[info.status] : 'Нет данных'}</b><ChevronDown size={14}/></summary>
            <p>{info?.message || 'Порт не проверен'}</p></details>
        })}</div>
        {isEnabled('diagnostics_tests') && <Button variant="outline" disabled={checking} onClick={() => void check()}><RefreshCw size={15}/>Проверить сайт</Button>}
      </section>
      <section><h2><Cloud/>Подключённые сервисы</h2>
        <button className="pd-link" onClick={() => navigate('ddns')}>Динамический DNS<ArrowRight/></button>
        <button className="pd-link" onClick={() => navigate('cloudflare')}>Cloudflare · {cf ? 'Включён':'Настройки'}<ArrowRight/></button>
      </section>
      <section><details><summary>Ручная настройка</summary><p>Запустите мастер из каталога установки панели.</p><code>sudo ./{settings.nginx_setup_hint}</code></details></section>
    </aside></div>
    <footer><div aria-live="polite">{problem || (dirty ? 'Есть несохранённые изменения' : 'Проверьте настройки перед публикацией')}</div>
      {dirty && <Button variant="outline" disabled={publishing} onClick={reset}>Отменить</Button>}
      <Button disabled={publishing || !!problem} onClick={onPublish}>Проверить изменения</Button>
    </footer>
    <Dialog open={!!modal} onOpenChange={v => !v && show(null)}><DialogContent className="pd-dialog">
      <DialogTitle>{modal==='setup' ? 'Сценарий настройки' : 'Проверка сайта'}</DialogTitle>
      <DialogDescription>{modal==='setup' ? 'Сценарий меняет только черновик.' : 'Проверка действующей конфигурации без применения черновика.'}</DialogDescription>
      {modal==='setup' ? <div className="pd-presets">{presets.map(([label,hint],i) =>
        <button disabled={i<2 && !modeExists('nginx_le')} key={label} onClick={() => preset(i)}><div><b>{label}</b><p>{hint}</p></div><ArrowRight size={16}/></button>)}</div>
      : checking ? <p role="status">Идёт проверка…</p> : error ? <p role="alert">{error}</p> :
        <div className="pd-checks">{report?.results.map((row,i) => <details key={i}><summary data-warning={row.status!=='ok'}>
          <i/>{row.title}<b>{{ok:'В норме',warn:'Внимание',fail:'Ошибка'}[row.status]}</b><ChevronDown size={14}/></summary>
          <p>{row.detail}</p><p>{row.hint_ru}</p></details>)}</div>}
    </DialogContent></Dialog>
  </>
}
