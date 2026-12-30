const invalidDemoNetwork=c=>{const [ip,n,...rest]=c.split('/');return rest.length||!/^\d{1,2}$/.test(n)||+n>32||ip.split('.').length!==4||ip.split('.').some(v=>!/^\d{1,3}$/.test(v)||+v>255)}
// Local IPv4 fixtures only. A deployment copies lists, apply updates the active snapshot.
const routeLines=p=>p.content.split(/\r?\n/).map(x=>x.split('#')[0].trim()).filter(Boolean)
const routingController={}
const controllerSchedule={notify:true,enabled:false,source:'github',retry:true,hour:6,minute:0,interval_days:1,refresh_time:'06:00',timezone:'UTC'}
function routeDemo(p,m,b,local){
 if(!p.startsWith('/routing/'))return
 const db='/routing/cidr-db/',a=local.providers
 const nets=()=>Array.from(new Set(a.filter(x=>x.enabled).flatMap(routeLines)))
 if(!local.routing){
  local.routing={active:[a[0].content,'203.0.113.128/25'],at:date(-1)}
 }
 const r=routingController
 const applied=local.routing
 if(!r.snapshot){
  const created=new Date()
  created.setUTCHours(4,15,0,0)
  if(created>now)created.setUTCDate(created.getUTCDate()-1)
  const release=ms=>({version:new Date(ms).toISOString().slice(0,10).replaceAll('-','.'),created_at:new Date(ms).toISOString()})
  r.snapshot={installed:release(+created-86400000),latest:release(+created),checked_at:null}
 }
 const snapshotState=()=>({...r.snapshot,notify:controllerSchedule.notify,empty:r.empty.size>0})
 r.manual??={}
 r.empty??=new Set()
 r.source??=structuredClone(providers)
 r.compiled??=structuredClone(providers)
 const manual=p.match(/^\/routing\/cidr-db\/providers\/([^/]+)\/custom(\/remove)?$/)
 if(manual){
  const key=decodeURIComponent(manual[1])
  if(!a.some(x=>x.filename===key))return fault('Выберите провайдера')
  const rows=r.manual[key]??={provider_key:key,cidrs:[],asns:[]}
  if(m==='GET')return rows
  const cidrs=b.cidrs||routeLines({content:b.cidrs_text||''})
  const asns=(b.asns||[]).map(x=>Number(String(x).replace(/^AS/i,'')))
  if(!cidrs.length&&!asns.length)return fault('Добавьте хотя бы одну сеть или ASN')
  if(cidrs.some(invalidDemoNetwork)||asns.some(x=>!Number.isInteger(x)||x<1||x>4294967295))return fault('Проверьте форматы IPv4 и ASN')
  for(const [k,v] of Object.entries({cidrs,asns}))rows[k]=manual[2]?rows[k].filter(x=>!v.includes(x)):[...new Set([...rows[k],...v])]
  if(!manual[2])r.empty.delete(key)
  return {...ok,message:manual[2]?'Запись удалена':'Сохранено в демо. Соберите списки, чтобы обновить файлы.'}
 }
 const source=r.source.map(x=>{
  const lines=[...new Set([...(r.empty.has(x.filename)?[]:routeLines(x)),...(r.manual[x.filename]?.cidrs||[])])]
  return {...x,content:lines.join('\n'),cidr_count:lines.length}
 })
 if(p===db+'analyze-dpi')return readCheckerLog(b.dpi_log_text||'',a)
 if(p==='/routing/overview'){
  const total=nets().length,s=schema('GET',p)
  return {...s,active:[...applied.active],applied:applied.at,node_name:node.name,timestamp:clock(),providers:a,route_stats:{...s.route_stats,config_include_total:total,result_route_ips_count:applied.active.length,result_route_ips_exists:!!applied.active.length}}
 }
 if(p==='/routing/apply'||p==='/routing/sync'){
  if(p.endsWith('apply')){if(local.azPending)azPublish(local);local.azPending=false;local.azBefore=null;applied.active=nets();applied.at=clock()}
  return {...task('routing'),report:p.endsWith('apply')?local.azReport:undefined}
 }
 if(p.startsWith('/routing/providers/')&&typeof b.content==='string'){
  const bad=routeLines(b).find(invalidDemoNetwork)
  if(bad)return fault('Проверьте сеть IPv4 и длину префикса: '+bad,422)
 }
 if(p===db+'snapshot/info')return snapshotState()
 if(p===db+'snapshot/check'||p===db+'snapshot/download'){
  r.snapshot.checked_at=clock()
  if(b.simulate_failure){
   r.snapshot.error='GitHub недоступен. База и файлы на узлах не изменились.'
   return fault(r.snapshot.error,503)
  }
  r.snapshot.error=null
  if(p.endsWith('check'))return snapshotState()
  if(r.snapshot.latest.version===r.snapshot.installed.version&&!r.empty.size)
   return {...ok,skipped:true,message:'Установлена последняя версия. Повторная загрузка не нужна.'}
  r.snapshot.installed=r.snapshot.latest
 }
 if(p===db+'schedule'){
  if(m==='PATCH'||m==='PUT'){
   if(b.source&&b.source!=='github')return fault('Сбор на сервере доступен только вручную')
   const time=b.refresh_time??[b.hour??controllerSchedule.hour,b.minute??controllerSchedule.minute].map(x=>String(x).padStart(2,'0')).join(':')
   if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(time))return fault('Проверьте время')
   const [hour,minute]=time.split(':').map(Number)
   Object.assign(controllerSchedule,b,{hour,minute,refresh_time:time})
  }
  return controllerSchedule
 }
 if(p===db+'status'||p===db+'status/summary'){
  const lists=source.filter(x=>x.cidr_count)
  return {...ok,snapshot_info:snapshotState(),runtime_backups:(r.history||[]).map(({before,...meta})=>meta),total_cidrs:sum(lists,x=>x.cidr_count),last_refresh_triggered_by:r.origin||'GitHub · демо',last_refresh_status:r.clear?null:'ok',last_refresh_finished:r.clear?null:r.loaded||date(-.1),
   providers:Object.fromEntries(lists.map(x=>[x.filename,{cidr_count:x.cidr_count,last_refreshed_at:r.loaded||date(-.1),refresh_status:'ok',name:x.name,tags:x.tags}])),
   compile_artifacts:Object.fromEntries(r.compiled.map(x=>{
    const networks=[...new Set(routeLines(x))]
    const inputs=new Set(routeLines(source.find(row=>row.filename===x.filename)))
    return [x.filename,{exists:true,cidr_count:x.cidr_count,networks,outdated:inputs.size!==networks.length||networks.some(v=>!inputs.has(v))}]
   })),
   last_compile_at:r.clear?null:{files_updated:r.compiled.length,finished_at:r.built||date(-.08),status:'completed'},last_deploy:{nodes_deployed:r.sentNodes??1,pushed_count:r.sentFiles??a.length,finished_at:r.deployed||date(-.07),status:'completed'}}
 }
 if(p===db+'clear'){
  for(const x of a)if(!b.selected_files?.length||b.selected_files.includes(x.filename)){
   r.empty.add(x.filename)
   delete r.manual[x.filename]
  }
  r.clear=r.empty.size===a.length
  return {...ok,message:'Выбранные списки удалены из базы. Файлы на узлах сохранены.'}
 }
 if(['deploy/preview','deploy','rollback'].includes(p.slice(db.length))&&p.startsWith(db)){
  const replicas=new Set(demoGroups.flatMap(g=>g.replica_node_ids||[]))
  const eligible=nodes.filter(n=>(n.node_kind||'vpn')==='vpn'&&n.status==='online'&&!replicas.has(n.id))
  const ids=b.all_online?eligible.map(n=>n.id):b.target_node_ids??(b.target_node_id?[b.target_node_id]:[])
  if(!Array.isArray(ids)||!ids.length||ids.some(id=>!eligible.some(n=>n.id===id)))return fault('Выберите доступный основной или самостоятельный VPN-узел')
  const targets=eligible.filter(n=>ids.includes(n.id))
  const selected=x=>!b.selected_files?.length||b.selected_files.includes(x.filename)
  const lists=r.compiled.filter(selected)
  const lookup=n=>perNode.get(n.id)?.providers||providers
  const per_node=targets.map(n=>{
    const before=lookup(n).filter(selected)
    const total_controller_routes=sum(lists,x=>x.cidr_count),total_node_routes=sum(before,x=>x.cidr_count)
    const files=lists.map(x=>{
     const prior=before.find(y=>y.filename===x.filename)
     const old=new Set(prior?routeLines(prior):[]),next=new Set(routeLines(x))
     const added=[...next].filter(v=>!old.has(v)).length,removed=[...old].filter(v=>!next.has(v)).length
     return {file:x.filename,status:'ok',controller_cidr_count:next.size,node_cidr_count:old.size,
      include_file:prior?.enabled?'AP-'+x.filename.replace('-ips.txt','-include-ips.txt'):null,
      include_status:prior?.enabled?'in_sync':'not_enabled',include_cidr_count:old.size,diff:{changed:!!(added+removed),added,removed}}
    }).sort((x,y)=>Number(y.diff.changed)-Number(x.diff.changed))
    const total_added=sum(files,x=>x.diff.added),total_removed=sum(files,x=>x.diff.removed)
    return {node_id:n.id,node_name:n.name,status:'ok',files,total_added,total_removed,total_controller_routes,total_node_routes,changed:!!(total_added+total_removed)}
   })
  const changes=per_node.filter(n=>n.changed)
  const message=changes.length?'Изменятся файлы на узлах: '+changes.map(n=>n.node_name).join(', ')+'. Без изменений: '+(targets.length-changes.length)+'.':'Списки совпадают. Отправка и создание копии не требуются.'
  if(p.endsWith('preview'))return {...ok,has_changes:!!changes.length,message,per_node}
  let sentNodes=targets.length,sentFiles=targets.length*lists.length
  if(p.endsWith('rollback')){
   const snapshot=r.history?.find(h=>h.stamp===b.backup_stamp)
   if(!snapshot||lists.some(x=>!snapshot.files.includes(x.filename))||targets.some(n=>!snapshot.before[n.id]))return fault('Выберите узлы из сохранённой копии')
   for(const n of targets)for(const x of lookup(n).filter(selected)){
    const old=snapshot.before[n.id].find(y=>y.filename===x.filename)
    if(old)Object.assign(x,{content:old.content,cidr_count:old.cidr_count})
   }
  }else{
   if(r.clear)return fault('Сначала загрузите списки')
   if(!changes.length)return {...ok,skipped:true,message}
   const changedByNode=new Map(changes.map(n=>[n.node_id,new Set(n.files.filter(x=>x.diff.changed).map(x=>x.file))]))
   sentNodes=changes.length
   sentFiles=changes.reduce((total,n)=>total+changedByNode.get(n.node_id).size,0)
   const before=Object.fromEntries(targets.map(n=>[n.id,structuredClone(lookup(n))]))
   const stamp=clock().replace(/\D/g,'').slice(0,14)+'-'+(++counter)
   ;(r.history??=[]).unshift({stamp,mtime:Date.now()/1000,file_count:lists.length,files:lists.map(x=>x.filename),before})
   for(const n of targets){
    if(!changedByNode.has(n.id))continue
    if(!perNode.has(n.id))perNode.set(n.id,{files:{...files},warp:true,providers:structuredClone(providers),az:{...local.az}})
    for(const x of lists){
     if(!changedByNode.get(n.id).has(x.filename))continue
     const y=lookup(n).find(v=>v.filename===x.filename)
     if(y)Object.assign(y,{content:x.content,cidr_count:x.cidr_count})
    }
   }
  }
  r.deployed=clock()
  r.sentNodes=sentNodes
  r.sentFiles=sentFiles
  return {sentNodes,sentFiles,...task(p.endsWith('rollback')?'cidr_rollback':'cidr_deploy',{backup_stamp:b.backup_stamp}),success:true}
 }
 if(p.startsWith(db+'tasks/'))return tasks.get(p.split('/').pop())
 if(p.startsWith(db)&&['refresh','generate','antifilter/refresh','snapshot/download'].includes(p.slice(db.length))){
  if((p===db+'refresh'||p.endsWith('download'))&&!b.dry_run){
   for(const x of a)if(!b.selected_files?.length||b.selected_files.includes(x.filename))r.empty.delete(x.filename)
   r.clear=r.empty.size===a.length
   r.origin=p.endsWith('download')?'GitHub · демо':'Сервер · вручную'
   r.loaded=clock()
  }
  if(p.endsWith('generate')&&!b.dry_run&&b.action!=='estimate'){
   if(source.some(x=>(!b.regions?.length||b.regions.includes(x.filename))&&!x.cidr_count))return fault('Загрузите пустые списки или снимите их выбор')
   for(const x of source)if(!b.regions?.length||b.regions.includes(x.filename))Object.assign(r.compiled.find(y=>y.filename===x.filename),x)
   r.built=clock()
  }
  return {...task('routing'),success:true}
 }
}


