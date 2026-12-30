// Local IPv4 fixtures only. A deployment copies lists, apply updates the active snapshot.
const routeLines=p=>p.content.split(/\r?\n/).map(x=>x.split('#')[0].trim()).filter(Boolean)
function routeDemo(p,m,b,local){
 if(!p.startsWith('/routing/'))return
 const db='/routing/cidr-db/',a=local.providers
 const nets=()=>Array.from(new Set(a.filter(x=>x.enabled).flatMap(routeLines)))
 if(!local.routing){
  local.routing={active:[a[0].content,'203.0.113.128/25'],at:date(-1),schedule:{enabled:false,hour:3,minute:0,interval_days:1,refresh_time:'03:00',timezone:'UTC'}}
 }
 const r=local.routing
 if(p==='/routing/overview'){
  const total=nets().length,s=schema('GET',p)
  return {...s,active:[...r.active],applied:r.at,node_name:node.name,timestamp:clock(),providers:a,route_stats:{...s.route_stats,config_include_total:total,result_route_ips_count:r.active.length,result_route_ips_exists:!!r.active.length}}
 }
 if(p==='/routing/apply'||p==='/routing/sync'){
  if(p.endsWith('apply')){r.active=nets();r.at=clock()}
  return task('routing')
 }
 if(p.startsWith('/routing/providers/')&&typeof b.content==='string'){
  const bad=routeLines(b).find(c=>{const [ip,n,...rest]=c.split('/');return rest.length||!/^\d{1,2}$/.test(n)||+n>32||ip.split('.').length!==4||ip.split('.').some(v=>!/^\d{1,3}$/.test(v)||+v>255)})
  if(bad)return fault('Проверьте сеть IPv4 и длину префикса: '+bad,422)
 }
 if(p===db+'schedule'){if(m==='PUT'||m==='PATCH')Object.assign(r.schedule,b);return r.schedule}
 if(p===db+'status'||p===db+'status/summary'){
  const lists=r.clear?[]:a
  return {...ok,runtime_backups:(r.history||[]).map(({before,...meta})=>meta),total_cidrs:sum(lists,x=>x.cidr_count),last_refresh_status:r.clear?null:'ok',last_refresh_finished:r.clear?null:r.loaded||date(-.1),
   providers:Object.fromEntries(lists.map(x=>[x.filename,{cidr_count:x.cidr_count,refresh_status:'ok',name:x.name,tags:x.tags}])),
   compile_artifacts:Object.fromEntries(lists.map(x=>[x.filename,{exists:true,cidr_count:x.cidr_count}])),
   last_compile_at:r.clear?null:{finished_at:r.built||date(-.08),status:'completed'},last_deploy:{finished_at:r.deployed||date(-.07),status:'completed'}}
 }
 if(p===db+'clear'){r.clear=true;return ok}
 if(['deploy/preview','deploy','rollback'].includes(p.slice(db.length))&&p.startsWith(db)){
  const replicas=new Set(demoGroups.flatMap(g=>g.replica_node_ids||[]))
  const eligible=nodes.filter(n=>(n.node_kind||'vpn')==='vpn'&&n.status==='online'&&!replicas.has(n.id))
  const ids=b.all_online?eligible.map(n=>n.id):b.target_node_ids??(b.target_node_id?[b.target_node_id]:[])
  if(!Array.isArray(ids)||!ids.length||ids.some(id=>!eligible.some(n=>n.id===id)))return fault('Выберите доступный основной или самостоятельный VPN-узел')
  const targets=eligible.filter(n=>ids.includes(n.id))
  const selected=x=>!b.selected_files?.length||b.selected_files.includes(x.filename)
  const lists=a.filter(selected)
  const lookup=n=>perNode.get(n.id)?.providers||providers
  if(p.endsWith('preview')){
   const per_node=targets.map(n=>{
    const before=lookup(n).filter(selected)
    const total_controller_routes=sum(lists,x=>x.cidr_count),total_node_routes=sum(before,x=>x.cidr_count)
    const changed=lists.some(x=>x.content!==before.find(y=>y.filename===x.filename)?.content)
    return {node_id:n.id,node_name:n.name,status:'ok',files:[],total_controller_routes,total_node_routes,changed}
   })
   return {...ok,has_changes:per_node.some(n=>n.changed),message:'Демо · Сравнение файлов выбранных узлов. Правила применяются отдельно.',per_node}
  }
  if(p.endsWith('rollback')){
   const snapshot=r.history?.find(h=>h.stamp===b.backup_stamp)
   if(!snapshot||targets.some(n=>!snapshot.before[n.id]))return fault('Выберите узлы из сохранённой копии')
   for(const n of targets)for(const x of lookup(n).filter(selected)){
    const old=snapshot.before[n.id].find(y=>y.filename===x.filename)
    if(old)Object.assign(x,{content:old.content,cidr_count:old.cidr_count})
   }
  }else{
   if(r.clear)return fault('Сначала загрузите списки')
   const before=Object.fromEntries(targets.map(n=>[n.id,structuredClone(lookup(n))]))
   const stamp=clock().replace(/\D/g,'').slice(0,14)+'-'+(++counter)
   ;(r.history??=[]).unshift({stamp,mtime:Date.now()/1000,file_count:lists.length,before})
   for(const n of targets){
    if(!perNode.has(n.id))perNode.set(n.id,{files:{...files},warp:true,providers:structuredClone(providers),az:{...local.az}})
    for(const x of lists){
     const y=lookup(n).find(v=>v.filename===x.filename)
     if(y)Object.assign(y,{content:x.content,cidr_count:x.cidr_count})
    }
   }
   r.deployed=clock()
  }
  return {...task('routing'),success:true}
 }
 if(p.startsWith(db+'tasks/'))return tasks.get(p.split('/').pop())
 if(p.startsWith(db)&&['refresh','generate','antifilter/refresh','snapshot/download'].includes(p.slice(db.length))){
  if(p.endsWith('refresh')||p.endsWith('download')){r.clear=false;r.loaded=clock()}
  if(p.endsWith('generate')&&!b.dry_run)r.built=clock()
  return {...task('routing'),success:true}
 }
}

