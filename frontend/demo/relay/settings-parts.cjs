// Split the existing forms in Relay only. Fail the build if a source boundary moves.
module.exports=(name,s)=>{
 function wrap(start,end,test){
  const a=s.indexOf(start),b=s.indexOf(end,a+start.length)
  if(a<0||b<0)throw Error('Settings boundary: '+name+' '+start)
  s=s.slice(0,a)+'{'+test+' && <>'+s.slice(a,b)+'</>}\n'+s.slice(b)
 }
 if(name==='MaintenanceTab'){
  s="import {getNodeSyncGroups} from '@/api/nodes';\n"+s.replace('MaintenanceTab({ settings }','MaintenanceTab({ settings, part }')
   .replace('setMaintenanceOpen] = useState(false)',"setMaintenanceOpen] = useState(part==='storage')")
   .replace('реплика получит изменения сама.','статус реплики проверяйте отдельно.')
   .replace('const [nodes, setNodes]',`const [groups,setGroups]=useState([])
  useEffect(()=>{
   if(part!=='reboot')return
   let live=true
   getNodeSyncGroups().then(g=>{if(live)setGroups(g)}).catch(()=>{if(live)setGroups(null)})
   return ()=>{live=false}
  },[part])
  function nodeRole(id){
   if(!groups)return 'Роль HA не загружена'
   const g=groups.find(g=>g.primary_node_id===id||g.replica_node_ids.includes(id))
   return g?'HA · '+g.name+' · '+(g.primary_node_id===id?'основной':'реплика'):''
  }
  const [nodes, setNodes]`)
   .replace('<NodeStatusBadge status={node.status} />','<NodeStatusBadge status={node.status} />{nodeRole(node.id)&&<small className="w-full text-muted-foreground">{nodeRole(node.id)}</small>}')
   .replace('узла «{nodeName}».','узла «{nodeName}»{nodeRole(rebootNodeId)&&" ("+nodeRole(rebootNodeId)+")"}.')
  const grid=s.indexOf('<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">')
  const ops=s.indexOf('<Card>',grid)
  if(grid<0||ops<0)throw Error('Maintenance layout changed')
  s=s.slice(0,grid)+s.slice(ops)
  wrap('<Card>','<SettingsCollapsible',"part==='maintenance'")
  wrap('<SettingsCollapsible','<Card className="border-destructive/30">',"part==='storage'")
  wrap('<Card className="border-destructive/30">','<Card className="border-destructive/40">',"part==='services'")
  wrap('<Card className="border-destructive/40">','\n    </div>',"part==='reboot'")
 }
 if(name==='BackupTab'){
  s="import {useNode as useBackupNode} from '@/context/NodeContext';\n"+s.replace('function BackupTab() {','function BackupTab({nodeMode}) {\n  const {activeNode:source,activeNodeHa:sourceHa}=useBackupNode()')
   .replace('setCreateOpen] = useState(false)','setCreateOpen] = useState(nodeMode)')
   .replace('{settingsDraft && (\n        <SettingsCollapsible','{!nodeMode && settingsDraft && (\n        <SettingsCollapsible')
   .replace('<SettingsToolbar',`{nodeMode&&<div className="sh-note">Общее расписание · {settings?.auto_backup_enabled?'включено':'выключено'} <Link to="/settings/backup">Настройки копий панели →</Link></div>}
      <SettingsToolbar`)
   .replace('<BackupScopeBlock\n                icon={LayoutDashboard}',`<div className="sh-note lg:col-span-2">Источник данных VPN · {sourceHa?.group_name&&sourceHa.group_name+' / '}{source?.name||'узел не выбран'}{!nodeMode&&<Link to="/settings/backup?part=nodeBackup">Выбрать узел →</Link>}</div>
              <BackupScopeBlock
                icon={LayoutDashboard}`)
 }
 if(name==='PortalAppLinksCard'){
  s="import {useUnsavedGuard} from '@/hooks/useUnsavedGuard';\n"+s.replace('  const setCell =','  useUnsavedGuard(dirty)\n  const setCell =')
 }
 if(name==='ConfigDeliveryTab'){
  s=s.replace('function ConfigDeliveryTab()','function ConfigDeliveryTab({part})')
   .replace('  return (\n    <div className="space-y-4">',`  if(part==='apps')return <><Link className="text-primary text-sm" to="/users?tab=portal">← Портал и коды</Link><PortalAppLinksCard/></>
  if(!openvpnEnabled&&part!=='config_delivery')return <p>Для файлов маршрутов нужен модуль OpenVPN.</p>
  return (
    <div className="space-y-4">`)
   .replace('Файлы активного узла — после настройки маршрутизации',"{part==='public'?'Разрешение действует на всю панель. При скачивании используется файл активного VPN-узла.':'Файлы активного узла — после настройки маршрутизации'}")
   .replace('Любой с ссылкой','Любой со ссылкой')
   .replace('      <PortalAppLinksCard />',`      {part==='config_delivery'&&<PortalAppLinksCard/>}
      {part==='routes'&&<div className="sh-note"><Link to="/routing">← Маршрутизация</Link><Link to="/settings/config_delivery?part=public">Публичное скачивание →</Link></div>}`)
  wrap('<p className="text-sm text-muted-foreground">','<Card>',"part==='config_delivery'")
  wrap('<ToggleRow','<RouteResultsPanel',"part!=='routes'")
  wrap('<RouteResultsPanel','</CardContent>',"part!=='public'")
 }
 return s
}
