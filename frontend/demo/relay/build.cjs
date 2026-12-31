const fs=require('fs'),es=require('esbuild'),path=require('path')
// Demo inputs live outside production src. Keep virtual paths for relative imports.
function reference(x){
 const rel=path.relative(path.resolve('src'),path.resolve(x))
 if(rel.startsWith('..')||path.isAbsolute(rel))return null
 const file=path.join(__dirname,'reference',rel+'.inc')
 return fs.existsSync(file)?file:null
}
const read=x=>fs.readFileSync(reference(x)||x,'utf8')
function font(name){
 // Reuse the two Inter files already embedded in the tracked standalone demo.
 const css=read('demo/Relay.html').split('</style>')[0]
 const data=[...css.matchAll(/data:font\/woff2;base64,([A-Za-z0-9+/=]+)/g)]
 const i=['inter-latin.woff2','inter-cyrillic.woff2'].indexOf(name)
 if(!data[i])throw Error('Missing embedded Inter font: '+name)
 return data[i][1]
}
;(async()=>{
let out=await es.build({entryPoints:['src/main.tsx'],bundle:true,write:false,jsx:'automatic',minify:true,define:{__PANEL_VERSION__:JSON.stringify("2.28.0 · Демо"),'import.meta.env':'{"MODE":"demo","BASE_URL":"/","PROD":true}','process.env.NODE_ENV':'"production"'},loader:{'.css':'empty'},plugins:[{name:'preview',setup(b){
// Expose demo-only archive metadata through the virtual API barrel.
b.onLoad({filter:/PortalPage\.tsx$/},args=>({loader:'tsx',contents:require('./portal.cjs')(read(args.path).replaceAll('\r',''))}))
b.onLoad({filter:/api[\\/]client\.ts$/},args=>({loader:'ts',contents:read(args.path)+`
import {apiFetch as demoRequest} from './http'
export const runDemoDiagnostics = ids => demoRequest('/site-diagnostics/run',{method:'POST',body:JSON.stringify({ids})})
export const createDemoBackup = data => demoRequest('/backups/create',{method:'POST',body:JSON.stringify(data)})
export const editDemoBackup = data => demoRequest('/backups/metadata',{method:'PATCH',body:JSON.stringify(data)})
`}))
// Allow an empty manual selection until the administrator chooses a destination.
b.onLoad({filter:/(EditFilesPage|TransferFilesDialog)\.tsx$/},args=>({loader:'tsx',contents:require('./editor.cjs')(path.parse(args.path).name,read(args.path).replaceAll('\r',''))}))
b.onLoad({filter:/antizapret[\\/]ConfigSectionCard\.tsx$/},()=>({loader:'tsx',contents:read('demo/relay/AzSection.tsx')}))
b.onLoad({filter:/antizapret[\\/]ConnectionAddressesCard\.tsx$/},args=>({loader:'tsx',contents:read(args.path)
 .replace('<ConfigSectionHeading section={section} />','<div className="az-host"><h2><section.icon size={17}/>Адреса подключения</h2><p>Адреса для клиентских профилей</p></div>')
 .replace('Первый адрес списка remote при сохранении записывается в OPENVPN_HOST. Поле setup здесь только для просмотра.','Используется первый адрес из списка OpenVPN.')
 .replace('Несколько remote — на странице','Управление списком в разделе')
 .replace('Протоколы → OpenVPN →','OpenVPN →')
 .replace('Несколько адресов пока только для OpenVPN. Для прокси GubernievS включите галочку на странице OpenVPN.','Чтобы использовать первый адрес OpenVPN, включите синхронизацию в разделе OpenVPN.')
}))
b.onResolve({filter:/^relay-az-feedback$/},()=>({path:path.resolve('demo/relay/AzFeedback.tsx')}))
b.onResolve({filter:/^relay-az-updates$/},()=>({path:path.resolve('demo/relay/AzUpdates.tsx')}))
b.onLoad({filter:/AntizapretConfigTab\.tsx$/},args=>({loader:'tsx',contents:require('./az-feedback.cjs')(require('./az.cjs')(read(args.path).replaceAll('\r','')))}))
b.onLoad({filter:/useDeployTargets\.ts$/},args=>({loader:'ts',contents:read(args.path).replace('}, [activeNodeId, deployTargetNodeIds.length])','}, [activeNodeId])')}))
b.onLoad({filter:/routing[\\/]ProvidersTab\.tsx$/},()=>({loader:'tsx',contents:read('demo/relay/ProviderCatalog.tsx')}))
b.onResolve({filter:/^relay-snapshot$/},()=>({path:path.resolve('demo/relay/SnapshotStatus.tsx')}))
b.onLoad({filter:/useCidrPipelineActions\.ts$/},args=>({loader:'ts',contents:read(args.path).replace('if (resp.already_running) {','if (resp.skipped) {success(resp.message);return} if (resp.already_running) {')}))
b.onResolve({filter:/^relay-dpi$/},()=>({path:path.resolve('demo/relay/DpiReport.tsx')}))
b.onResolve({filter:/^relay-route-desk$/},()=>({path:path.resolve('demo/relay/RouteDesk.tsx')}))
b.onLoad({filter:/(RoutingPage|routing[\\/](RuntimeBackupsPanel|DeployPreviewPanel|ProviderFileSelection|CidrScheduleCard|CustomProviderWizardDialog|ProviderEditorDialog|ConfirmActionDialog|AnalysisTab|CidrPipelineTab|RoutingSettingsTab))\.tsx$/},args=>({loader:'tsx',contents:require('./routes.cjs')(path.basename(args.path,'.tsx'),read(args.path).replaceAll('\r',''))}))
b.onLoad({filter:/ProxyLinkSelect\.tsx$/},args=>({loader:'tsx',contents:read(args.path)
 .replace(/Чтобы при нескольких прокси[\s\S]*?На DESTINATION и трафик не влияет\./,'Привязка используется для наблюдения. Маршрут задаёт IP назначения.')}))
b.onLoad({filter:/ConfigCardsSection\.tsx$/},args=>({loader:'tsx',contents:read(args.path).replace("useState<ListTab>('all')","useState<ListTab>(location.hash.includes('?protocol=amneziawg2')?'amneziawg2':'all')")}))
b.onLoad({filter:/(Telegram[A-Za-z]+|useTelegramSettings)\.tsx?$/},args=>({
 loader:args.path.endsWith('.ts')?'ts':'tsx',contents:require('./telegram-nav.cjs')(path.parse(args.path).name,require('./telegram.cjs')(path.parse(args.path).name,read(args.path).replaceAll('\r','')))
}))
b.onLoad({filter:/(awg2[\\/][^\\/]+|Awg2Page|[\\/]awg2)\.tsx?$/},args=>{
 const name=path.parse(args.path).name
 return {loader:args.path.endsWith('.ts')?'ts':'tsx',contents:require('./awg.cjs')(name,read(args.path).replaceAll('\r',''))}
})
b.onLoad({filter:/(warper[\\/](OverviewCards|WarperSection|DomainsTab|CatalogTab|IpRangesTab|MonitoringTab|SettingsTab|WarperAlerts|WarperUpdatesSection|LogsTab|AutoResolveSection)|WarperPage|WarperHero|WarperInstallPrompt|NodeSelector|[\\/]warper)\.tsx?$/},args=>{
 const name=path.parse(args.path).name,s=read(args.path).replaceAll('\r','')
 const base=['OverviewCards','WarperPage','WarperHero','WarperInstallPrompt','NodeSelector'].includes(name)?require('./warp.cjs')(name,s):s
 return {loader:name==='warper'?'ts':'tsx',contents:require('./warp-finish.cjs')(name,require('./warp-tabs.cjs')(name,base))}
})
b.onLoad({filter:/haNodeScope\.ts$/},args=>({loader:'ts',contents:read(args.path).replace("'/routing',","'/routing', '/dns',").replace('if (path ===', "if(path==='/protocols/warper')return false; if (path ===")}))
b.onResolve({filter:/^relay-dns$/},()=>({path:path.resolve('demo/relay/DnsPage.tsx')}))
b.onLoad({filter:/AppShell\.tsx$/},args=>({loader:'tsx',contents:'import DnsPage from "relay-dns";'+read(args.path).replace('<Route path="routing"', '<Route path="dns" element={<FeatureGuardRoute feature="openvpn"><DnsPage /></FeatureGuardRoute>} /><Route path="routing"')}))
b.onLoad({filter:/(OpenVpnPanelTab|OpenVpnPanelPage|OpenVpnTuningCard)\.tsx$/},args=>({loader:'tsx',contents:require('./ov.cjs')(path.basename(args.path,'.tsx'),read(args.path).replaceAll('\r',''))}))
b.onResolve({filter:/^relay-ov-addresses$/},()=>({path:'ov-addresses',namespace:'ov'}))
b.onLoad({filter:/^ov-addresses$/,namespace:'ov'},()=>({loader:'tsx',resolveDir:path.resolve('src'),contents:require('./ov.cjs')('RemoteHostsCard',read(path.resolve('src/components/proxy/RemoteHostsCard.tsx')))}))
b.onResolve({filter:/^relay-warp-checks$/},()=>({path:path.resolve('demo/relay/WarpChecks.tsx')}))
b.onResolve({filter:/^relay-ov-guard$/},()=>({path:path.resolve('demo/relay/OvGuard.tsx')}))
b.onLoad({filter:/[\\/]settings[\\/](MonitoringTab|BellNotifyMatrix)\.tsx$/},args=>({loader:'tsx',contents:"export {"+(args.path.endsWith('MonitoringTab.tsx')?'Thresholds':'Recipients')+" as default} from '../../../demo/relay/Alerts'"}))
b.onLoad({filter:/FeatureTogglesTab\.tsx$/},()=>({loader:'tsx',contents:"export {default} from '../../../demo/relay/Modules'"}))
b.onLoad({filter:/VpnNetworkTab\.tsx$/},()=>({loader:'tsx',contents:"export {default} from '../../../demo/relay/Publication'"}))
b.onLoad({filter:/sidebarNav\.ts$/},args=>({loader:'ts',contents:read(args.path)
 .replace(/.*to: '\/routing'.*/, "$&\n      { to: '/dns', label: 'DNS', icon: Globe, end: true, adminOnly: true, featureKey: 'openvpn' },")
 .replace("label: 'Узлы', icon: Server","label: 'Инфраструктура', icon: Network")
 .replace(/^.*to: '\/proxy'.*$/m,'')}))
b.onLoad({filter:/ProxyHubPage\.tsx$/},()=>({loader:'tsx',contents:'import {Navigate} from "react-router-dom"; export default function LegacyProxy(){return <Navigate replace to="/nodes?tab=proxy"/>}'}))
b.onLoad({filter:/[\\/](NodeOfflineNotifyCard|NodeSyncGroupSection)\.tsx$/},args=>({loader:'tsx',contents:require('./fleet-settings.cjs')(read(args.path).replaceAll('\r\n','\n'))}))
b.onLoad({filter:/HaVerifyResultDialog\.tsx$/},args=>({loader:'tsx',contents:read(args.path)
 .replace('<DialogContent className="flex','<DialogContent className="fo-ha-report flex')
 .replace(/<section className="mb-4 rounded-lg border bg-muted\/20 p-3">[\s\S]*?<\/section>/,
  '<details className="fo-report"><summary>Что входит в проверку HA</summary><p>Демо моделирует состояние группы. Файлы, ключи и DNS на серверах не проверяются.</p><ul>{result.checkedSummary.map(item=><li key={item}>{item}</li>)}</ul></details>')}))
b.onLoad({filter:/haVerifySummary\.ts$/},args=>({loader:'ts',contents:read(args.path)
 .replace(/const description = result.ready[\s\S]*?\n  return \{/, "const description = groupLabel+' · '+result.summary+' (демо)'\\n  return {".replace('\\n','\n'))
 .replace("title: result.ready ? 'Готово к DNS-переключению' : 'Есть расхождения'", "title: result.ready?'Проверка HA пройдена':offlineReplicas.length?'Резервный узел недоступен':canRetrySettings?'Ошибка синхронизации HA':'Проверка не завершена'")
  .replace("nextStep = manualMode","nextStep = canRetrySettings?'Повторите применение настроек и проверьте состояние резерва.':manualMode")
 .replace(/nextStep = 'Настройте DNS:[^']+'/, "nextStep = 'Результат смоделирован. Проверка реальных серверов и DNS не выполнялась.'")
}))
b.onLoad({filter:/[\\/](NodeActions|NodeBulkActionsBar|NodeUpdateDialog|ProxyNodePanel)\.tsx$/},args=>({loader:'tsx',contents:require('./node-tools.cjs')(path.basename(args.path,'.tsx'),read(args.path).replaceAll('\r\n','\n'))}))
b.onLoad({filter:/NodesPage\.tsx$/},args=>({loader:'tsx',contents:require('./fleet.cjs')(read(args.path).replaceAll('\r\n','\n'))}))
b.onLoad({filter:/(MonitoringPage|MonitoringCharts|MonitoringConnectionsList|PanelResourceHistoryCharts|ServiceMatrix|[\\/](TrafficPage|TrafficPeriodControls|TrafficUsersView|TrafficClientDetails|ServerMonitorPage|LogsPage))\.tsx$/},args=>({
 loader:'tsx',contents:require('./observe.cjs')(read(args.path).replaceAll("\r\n","\n"))
}))
// HashRouter keeps the same pathname for every section of the standalone demo.
b.onLoad({filter:/useUnsavedGuard\.ts$/},args=>({loader:'ts',contents:read(args.path).replace(
 'if (url.pathname === window.location.pathname && url.search === window.location.search) return',
 "if (url.pathname === window.location.pathname && url.search === window.location.search && (!window.location.hash.startsWith('#/settings/') || url.hash === window.location.hash)) return"
)}))
b.onLoad({filter:/(SupportTab|DiagnosticsTabs|MaintenanceTab|UpdatesTab|PanelOpsTab|BackupTab|ConfigDeliveryTab|RouteResultsPanel)\.tsx$/},args=>({loader:'tsx',contents:require('./settings-parts.cjs')(path.basename(args.path,'.tsx'),read(args.path).replaceAll('\r',''))}))
b.onLoad({filter:/[\\/]PersonalTab\.tsx$/},()=>({loader:'tsx',contents:read('demo/relay/ProfileDesk.tsx')}))
b.onLoad({filter:/[\\/]settings[\\/]UsersTab\.tsx$/},()=>({loader:'tsx',contents:read('demo/relay/PanelAccounts.tsx')}))
b.onLoad({filter:/[\\/]settings[\\/](SecurityTab|SecretsRotationWizard)\.tsx$/},args=>({loader:'tsx',contents:require('./security.cjs')(path.basename(args.path,'.tsx'),read(args.path).replaceAll('\r',''))}))
b.onLoad({filter:/SettingsPage\.tsx$/},args=>({loader:'tsx',contents:require('./settings-desk.cjs')(require('./node-scope.cjs')('SettingsPage',read(args.path).replaceAll('\r','')))}))
b.onLoad({filter:/(MessagesPage|ChatThread|[\\/]Layout)\.tsx$/},args=>({
 loader:'tsx',contents:require('./node-scope.cjs')(path.parse(args.path).name,require('./messages.cjs')(read(args.path).replaceAll("\r\n","\n")))
}))
b.onLoad({filter:/(SubscriptionPage|UserAccessSection|UserCard|UserConfigsSection|UserStatsSection|UserTrafficSection|UserAccountSection|UserRightsSection|UserAccessControlSection|CreateUserDialog|UsersPage|SubscriberCard|UsersTable|UsersFilters|UsersBulkBar|AppDialog|usersListPrefs)\.tsx?$/},args=>{
 const name=path.basename(args.path,path.extname(args.path))
 return {loader:"tsx",contents:require("./people.cjs")(name,read(args.path).replaceAll("\r\n","\n"))}
})
b.onLoad({filter:/(Toast|DatePickerField|ConfirmDialog|ConfigCardViewSettings|UnlockCodeCreateDialog|ConfigCard|ConfigCardsSection|CreateClientDialog|ClientActionsDialog)\.tsx$/},args=>{
 const name=path.basename(args.path,'.tsx')
 let source=read(args.path).replaceAll('\r\n','\n')
 if(name==='CreateClientDialog')source=require('./create.cjs')(source,read('demo/relay/create.tsx.inc'))
 if(name==='ClientActionsDialog')source=require('./actions.cjs')(source)
 source=require('./overlays.cjs')(name,source)
 return {loader:'tsx',contents:['ConfigCard','ConfigCardsSection','CreateClientDialog','ClientActionsDialog'].includes(name)?require('./device.cjs')(name,source):source}
})
b.onResolve({filter:/^relay-care$/},()=>({path:path.resolve('demo/relay/Care.tsx')}))
b.onResolve({filter:/^@\/components\/dashboard\/ClientsStatusStrip$/},()=>({path:path.resolve('src/components/dashboard/ClientsStatusStrip.tsx')}))
b.onLoad({filter:/\.tsx?$/},args=>reference(args.path)?{loader:args.path.endsWith('.tsx')?'tsx':'ts',contents:read(args.path)}:undefined)
b.onLoad({filter:/App\.tsx$/},args=>({loader:'tsx',contents:read(args.path).replaceAll('BrowserRouter','HashRouter')}))}}]})
let css=(await require('postcss')([require('tailwindcss')('./demo/relay/reference/tailwind.cjs'),require('autoprefixer')]).process(read('src/styles/index.css'),{from:'src/styles/index.css'})).css.replace(/url\(['"]?\.\/fonts\/([\w-]+\.woff2)['"]?\)/g,(_,name)=>'url(data:font/woff2;base64,'+font(name)+')')
// Read only the static catalog literal. Never run backend code in the demo.
const source=read('../backend/app/services/cidr/constants.py')
const literal=source.match(/^IP_FILES\b[^\n]*?=\s*(\{[\s\S]*?^\})/m)
if(!literal)throw Error('Missing IP_FILES in CIDR catalog')
const catalog=JSON.parse(literal[1].replace(/,\s*([}\]])/g,'$1'))
const suite=read('../backend/app/services/cidr/pipeline/dpi_checker_suite.py').match(/^DPI_CHECKER_SUITE\s*=\s*(\{[\s\S]*?^\})/m)
if(!suite)throw Error('Missing DPI_CHECKER_SUITE')
const checkerNames=Object.fromEntries(Object.entries(JSON.parse(suite[1].replace(/,\s*}/g,'}'))).map(([id,node])=>[id,node.provider]))
let script='(()=>{const moduleCatalog='+read('demo/relay/modules.json')+';const editorCatalog='+JSON.stringify(require('./editor.json'))+';const tgCatalog='+JSON.stringify(require('./telegram.json'))+';const defaults='+require('../generate.cjs')+';const routeCatalog='+JSON.stringify(catalog)+';const checkerNames='+JSON.stringify(checkerNames)+';const azConfig='+read('demo/relay/az.json')+';'+read('demo/relay/dnsAddresses.js').replace('export function','function')+'\n'+['dpi','data','model','openvpn','warper','awg','telegram','security','diagnostics','infra','routes','extra','observe','signals','care','incidents','fleet','ha','transport','desk','guide'].map(x=>read('demo/relay/'+x+'.js')).join('\n')+'})();'+out.outputFiles[0].text
fs.writeFileSync(process.argv[2]||'demo/Relay.html',`<!doctype html><html lang="ru" class="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none'"><title>AntiZapret · Демо</title><style>${css}\n${read('demo/relay/base.css')+read('demo/relay/relay.css')+read('demo/relay/actions.css')+read('demo/relay/create.css')+read('demo/relay/device.css')+read('demo/relay/overlays.css')+read('demo/relay/people.css')+read('demo/relay/messages.css')+read('demo/relay/observe.css')+read('demo/relay/traffic.css')+read('demo/relay/care.css')+read('demo/relay/incidents.css')+read('demo/relay/fleet.css')+read('demo/relay/topology.css')+read('demo/relay/node-tools.css')+read('demo/relay/routes.css')+read('demo/relay/az.css')+read('demo/relay/dns.css')+read('demo/relay/ov.css')+read('demo/relay/warp.css')+read('demo/relay/awg.css')+read('demo/relay/telegram.css')+read('demo/relay/editor.css')+read('demo/relay/settings-desk.css')+read('demo/relay/profile.css')+read('demo/relay/accounts.css')+read('demo/relay/security.css')+read('demo/relay/publication.css')+read('demo/relay/modules.css')+read('demo/relay/alerts.css')+read('demo/relay/alertHub.css')+read('demo/relay/storage.css')+read('demo/relay/backups.css')+read('demo/relay/service.css')+read('demo/relay/diagnostics.css')+read('demo/relay/support.css')+read('demo/relay/delivery.css')+read('demo/relay/vpn-maintenance.css')+read('demo/relay/portal.css')}</style></head><body><div id="root"></div><script>${script.replace(/<\/script/gi,'<\\/script')}</script></body></html>${read("demo/Clients.html").split("</html>")[1]||""}`)
})()
