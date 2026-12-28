/** Canonical GitHub docs for in-panel «Инструкция» links. */
// Руководство той же версии, что и панель: в main уже могут быть описаны кнопки, которых здесь ещё нет.
const DOCS_REF = import.meta.env.PROD ? `v${__PANEL_VERSION__}` : 'main'
const DOCS_BASE = `https://github.com/Kirito0098/AdminPanelAZ/blob/${DOCS_REF}/docs`

function docsUrl(path: string): string {
  const clean = path.replace(/^\/+/, '')
  return `${DOCS_BASE}/${clean}`
}

export const DOCS = {
  index: docsUrl('README.md'),
  configurations: docsUrl('konfiguracii.md'),
  monitoring: docsUrl('monitoring.md'),
  traffic: docsUrl('traffic-monitoring.md'),
  routing: docsUrl('routing-cidr.md'),
  antizapretConfig: docsUrl('antizapret-config.md'),
  proxyNodes: docsUrl('proxy-nodes.md'),
  proxyAgent: docsUrl('proxy-agent.md'),
  warper: docsUrl('warper.md'),
  awg2: docsUrl('awg2.md'),
  telegram: docsUrl('Telegram.md'),
  editFiles: docsUrl('edit-files.md'),
  logs: docsUrl('logs.md'),
  serverMonitor: docsUrl('server-monitor.md'),
  nodes: docsUrl('uzly.md'),
  nodeSsh: docsUrl('node-ssh-transport.md'),
  nodeSync: docsUrl('NodeSync.md'),
  geoIp: docsUrl('GeoIP.md'),
  subscribers: docsUrl('abonenty.md'),
  subscription: docsUrl('podpiska.md'),
  settings: docsUrl('nastrojki/README.md'),
  profile: docsUrl('nastrojki/profil.md'),
  users: docsUrl('nastrojki/polzovateli.md'),
  security: docsUrl('nastrojki/bezopasnost.md'),
  configDelivery: docsUrl('nastrojki/razdacha-konfigov.md'),
  maintenance: docsUrl('nastrojki/obsluzhivanie.md'),
  publish: docsUrl('nastrojki/set-i-publikaciya.md'),
  backup: docsUrl('nastrojki/rezervnye-kopii.md'),
  monitoringAlerts: docsUrl('nastrojki/monitoring-i-alerty.md'),
  modules: docsUrl('nastrojki/moduli.md'),
  updates: docsUrl('nastrojki/obnovleniya.md'),
  panelOps: docsUrl('nastrojki/perezapusk-i-peresborka.md'),
  diagnostics: docsUrl('nastrojki/diagnostika.md'),
} as const

/** AntiZapret upstream: proxy.sh setup (not panel docs). */
export const AZ_PROXY_SH_DOCS_URL =
  'https://github.com/GubernievS/AntiZapret-VPN#настроить-прокси-сервер'

export const FEEDBACK_URL = 'https://claymore0098.fider.io/'

export const REPO_URL = 'https://github.com/Kirito0098/AdminPanelAZ'

export const DONATE_URL = 'https://pay.cloudtips.ru/p/3c6704ca'

export const PRIVATE_GROUP_URL = 'https://t.me/+XJwXHTmMvUk3NTli'

export const AUTHOR_CONTACT_URL = 'https://t.me/Claymore0098'
