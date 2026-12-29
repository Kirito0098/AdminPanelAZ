// The demo models HA metadata and task results, never copies live configurations.
const demoGroups=[{id:1,name:'Северная Европа',shared_domain:'vpn.example.test',primary_node_id:1,
 replica_node_ids:[3],sync_mode:'auto',sync_status:'synced',awaiting_first_sync:false,
 created_at:date(-14),updated_at:date(-1),last_sync_at:date(-5/1440),last_verify_at:date(-4/1440)}]
const groupMembers=g=>[g.primary_node_id,...g.replica_node_ids]
let failedReplica=null
function setHaScenario(mode){
 failedReplica=null
 if(mode!=='ha-error')return
 const g=demoGroups.find(group=>!group.awaiting_first_sync&&group.replica_node_ids.length)
 if(!g)return
 failedReplica=g.replica_node_ids[0]
 g.last_verify_at=clock()
 const view=groupView(g)
 fleetRecord(g,'Синхронизация HA','error','ha',haChecks(view))
}
function haChecks(view){
 return view.members.map(m=>{
  const replica=view.last_verify_result?.replicas.find(r=>r.node_id===m.node_id)
  const issue=replica?.mismatches[0]?.detail
  return {name:m.node_name,text:issue||(m.online?'Узел в сети':'Связь не подтверждена'),result:m.status==='unknown'?'unknown':issue||!m.online?'error':'ok'}
 })
}
function groupView(g){
 const members=groupMembers(g).map(id=>{
  const n=nodes.find(x=>x.id===id)
  const status=!n||watchOffline(n)?'offline':window.watchMode==='empty'?'unknown':n.status
  return {node_id:id,node_name:n?.name,host:n?.host,role:id===g.primary_node_id?'primary':'replica',
   status,online:status==='online',client_count:n?listFor(n).length:0}
 })
 const unavailable=members.filter(m=>!m.online)
 const failed=members.slice(1).find(m=>m.node_id===failedReplica)
 const detail=failed?'Не удалось применить настройки AntiZapret на резервном узле «'+failed.node_name+'». Время ожидания истекло.':null
 const error=unavailable.length?(unavailable.every(m=>m.status==='unknown')?'Нет данных · ':'Нет связи · ')+unavailable.map(m=>m.node_name).join(', '):detail
 const ready=!error&&!g.awaiting_first_sync
 const report={ready,primary_node_id:g.primary_node_id,shared_domain:g.shared_domain,shared_domain_wireguard:g.shared_domain_wireguard,
  replicas:members.slice(1).map(m=>({...m,mismatches:!m.online?[{kind:'node_status',detail:error}]:m===failed?[{kind:'antizapret_settings',detail}]:[]})),summary:error||(ready?'Основной и резервный узлы синхронизированы':'Нужна первичная синхронизация')}
 return {...g,members,ready:g.awaiting_first_sync?null:ready,primary_node_name:members[0].node_name,replica_node_names:members.slice(1).map(m=>m.node_name),
  sync_status:unavailable.length&&unavailable.every(m=>m.status==='unknown')?'unknown':error?'failed':g.sync_status,last_sync_error:error,last_verify_result:g.last_verify_at||failed?report:null}
}
function activeHa(n){
 const g=demoGroups.find(x=>groupMembers(x).includes(n.id))
 if(!g)return null
 const v=groupView(g)
 return {sync_group_id:g.id,group_name:g.name,role:n.id===g.primary_node_id?'primary':'replica',primary_node_id:g.primary_node_id,
  primary_node_name:v.primary_node_name,shared_domain:g.shared_domain,shared_domain_wireguard:g.shared_domain_wireguard,sync_mode:g.sync_mode,sync_status:v.sync_status,
  syncError:v.last_sync_error,unavailable:v.members.filter(m=>!m.online).map(m=>({name:m.node_name,role:m.role,status:m.status})),awaiting:g.awaiting_first_sync}
}
function demoHa(p,m,b){
 const [, , ,raw,action]=p.split('/')
 const id=Number(raw),g=demoGroups.find(x=>x.id===id)
 if(!raw&&m==='GET')return demoGroups.map(groupView)
 if(raw&&!g)return fault('Группа не найдена',404)
 if(m==='DELETE'){
  demoGroups.splice(demoGroups.indexOf(g),1)
  fleetRecord(g,'HA · группа расформирована','ok','ha')
  return ok
 }
 if(!action&&(m==='POST'||m==='PUT')){
  const next={sync_mode:'auto',...g,...b,id:g?.id??++counter,updated_at:clock()}
  const ids=groupMembers(next)
  if(ids.length<2||new Set(ids).size!==ids.length||ids.some(i=>!nodes.some(n=>n.id===i&&n.node_kind!=='proxy')))return fault('Выберите разные VPN-узлы')
  if(demoGroups.some(x=>x!==g&&groupMembers(x).some(i=>ids.includes(i))))return fault('Один из узлов уже входит в другую HA-группу')
  if(!g||groupMembers(g).join()!==ids.join())Object.assign(next,{awaiting_first_sync:true,sync_status:'unknown',last_sync_at:null,last_verify_at:null})
  if(g)Object.assign(g,next)
  else demoGroups.push({...next,created_at:clock()})
  fleetRecord(next,g?'HA · настройки изменены':'HA · группа создана','ok','ha')
  return groupView(next)
 }
 if(m==='POST'&&action==='verify'){
  g.last_verify_at=clock()
  const view=groupView(g)
  fleetRecord(g,'Проверка HA · '+view.last_verify_result.summary,view.last_verify_result.ready?'ok':view.members.some(m=>m.status==='unknown')?'unknown':'error','check',haChecks(view))
  return view.last_verify_result
 }
 if(m==='POST'&&['setup','retry-settings','apply-shared-domain'].includes(action)){
  const v=groupView(g)
  if(v.members.some(m=>!m.online)){
   fleetRecord(g,'Синхронизация HA · '+v.last_sync_error,v.sync_status==='unknown'?'unknown':'error','ha',haChecks(v))
   return fault(v.last_sync_error,503)
  }
  if(action==='apply-shared-domain'&&v.last_sync_error)return fault(v.last_sync_error,409)
  if(g.replica_node_ids.includes(failedReplica))failedReplica=null
  if(action!=='setup'&&g.awaiting_first_sync)return fault('Нужна первичная синхронизация')
  Object.assign(g,{last_sync_at:clock(),last_verify_at:clock(),sync_status:'synced',awaiting_first_sync:false})
  fleetRecord(g,action==='setup'?'HA · синхронизация в демо':action==='retry-settings'?'HA · настройки применены повторно':'HA · параметры применены','ok','ha',haChecks(groupView(g)))
  return {...task(action,{group_id:id,ready:true}),group_id:id}
 }
 return groupView(g)
}
