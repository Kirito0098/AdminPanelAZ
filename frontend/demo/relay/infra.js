// Display production metadata with synthetic networks only.
const providers=Object.entries(routeCatalog).map(([filename,info],i)=>{
 const networks=info.category==='custom'?['203.0.113.0/24']:i<2?[['192.0.2.0/24','198.51.100.0/24'][i]]:
  Array.from({length:3+(i*37)%120},(_,j)=>'198.18.'+i+'.'+(2*j)+'/31')
 return {...info,filename,enabled:i<2,has_source:true,cidr_count:networks.length,content:networks.join('\n')}
})
const resources={'/config-tags':tags,'/users/presets':presets,'/alert-rules':[
 {id:811,name:'Узел не отвечает',last_triggered_at:date(-.05),resolved_at:date(-.04),metric:'node_offline_seconds',operator:'gte',threshold:180,node_id:2,cooldown_minutes:30,enabled:true},
 {id:812,name:'Перерыв в сборе трафика',metric:'traffic_collector_lag_seconds',operator:'gt',threshold:300,node_id:null,cooldown_minutes:60,enabled:true},
 {id:813,name:'Пик подключений OpenVPN',metric:'ovpn_online_total',operator:'gt',threshold:100,node_id:null,cooldown_minutes:15,enabled:false}
],'/unlock-codes':[]}
resources['/unlock-codes'].push(...['NORD','TEAM','WEST','TEST'].map((tag,i)=>({
 id:800+i,code:'DEMO-'+tag,created_at:date(-5-i),grant_days:[30,90,7,14][i],
 protocols:i===1?['openvpn','amneziawg2']:['openvpn'],mode:i===1?'multi':'single',max_redemptions:i===1?5:1,
 code_expires_at:date(15+i),target_user_id:i===0?2:null,target_user_name:i===0?'alex':null,allowed_client_names:i===2?['anna-macbook']:[],
 revoked_at:i===3?date(-1):null,redemptions:i===1||i===2?[{id:1,node_name:'Амстердам',client_name:i===1?'alex-router':'anna-macbook',redeemed_at:date(-2)}]:[]
})))
const toggles=moduleCatalog.items.map(item=>({...item,enabled:!['telegram_widgets','node_ssh_transport','nightly_idle_restart'].includes(item.key)}))
const moduleTabs=Object.fromEntries(toggles.flatMap(x=>(x.settings_tabs||[]).map(tab=>[tab,x.key])))
const dns=[
 ['Для России','MSK-IX, NSDI, BI.ZONE, ТТК и международные DNS'],
 ['Международные DNS','Cloudflare, Quad9, Control D и UltraDNS'],
 ['Яндекс','DNS с поддержкой EDNS Client Subnet'],
 ['Google','DNS с поддержкой EDNS Client Subnet'],
 ['AdGuard','Фильтрация рекламы, трекеров и фишинга'],
 ['GeoHide','Дополнительное проксирование для части сайтов']
].map(([label,hint],i)=>({value:String(i+1),label,hint}))
const seed={
 '/settings/self-service':{require_password_change:false},
 '/settings':{theme:'dark',timezone:'Europe/Moscow',antizapret_path:'/demo',include_hosts:'example.org'},
 '/settings/vpn-network':{mode_key:'vpn',mode_title:'Через VPN',internal_url:'https://demo.invalid',backend_port:'8000',env_rows:[{label:'HTTPS_PUBLIC_PORT',value:'443'}]},
 '/backups/settings':{auto_backup_days:7,retention_count:5,auto_backup_enabled:false,telegram_on_backup:false,backup_az_enabled:false,backup_awg2_enabled:false,backup_password_set:false},
 '/dns-servers':{supported:true,antizapret:'1',vpn:'2',custom:{antizapret:[],vpn:[]},antizapret_options:dns,vpn_options:[{value:'1',label:'Использовать DNS AntiZapret'},{value:'2',label:'Разрешить свой DNS на клиенте'}],warnings:[],restarted:[]},
 '/dns-aaaa':{antizapret:'nodata',vpn:'zero',warnings:[]},
 '/configs/openvpn-group':{group:ALL_GROUP,options:[{key:ALL_GROUP,label:'UDP и TCP'},{key:'GROUP_UDP',label:'Только UDP'},{key:'GROUP_TCP',label:'Только TCP'}]},
 '/security':{portal_link_ttl_days:30,whitelist_firewall_applicable:true,firewall_tools_ready:true,ip_restriction_enabled:true,allowed_ips:['192.0.2.1','198.51.100.0/28'],temp_whitelist:[{ip:'203.0.113.8',hours:12,expires_at:date(.25)}],block_scanners:true,scanner_max_attempts:8,scanner_window_seconds:60,scanner_ban_seconds:1800,block_ip_blocked_dwell:false,ip_blocked_dwell_seconds:60},

 '/auth/2fa/status':{enabled:false}
}
const perNode=new Map(),links=new Map(),snapshots=new Map()
const recoveryPoints=[]
function capturePanel(){return structuredClone({users,lists,nodes,tags})}
function captureLayers(id,components){
 const layers={}
 if(components.includes('configs')){
  const current=perNode.get(id)?.files??files
  layers.configs=Object.fromEntries(['include_hosts','exclude_hosts','include_ips','exclude_ips'].map(k=>[k,current[k]]))
 }
 if(components.includes('awg2'))layers.awg2=structuredClone(settings.get(id+':/awg2/relay-state')??{})
 return layers
}
function archivePreview(entry){
 const data=snapshots.get(entry.file_name??entry.snapshot_id)
 function compare(current,archived,identity=x=>x.id){
  const before=new Set(current.map(identity)),after=new Set(archived.map(identity))
  const added=[...after].filter(id=>!before.has(id)).length
  return {before:before.size,after:after.size,added,removed:before.size+added-after.size}
 }
 return {...entry,comparison:[compare(users,data.users),compare(lists.flat(),data.lists.flat(),x=>x.node_id+':'+x.id),compare(nodes,data.nodes)]}
}
function archiveMeta(options){
 return {comment:String(options.comment??'').trim().slice(0,120),pinned:options.pinned===true}
}
function backup(options={},prefs=seed["/backups/settings"]){
 const encrypted=!!prefs.backup_password_set||!!(options.send_to_telegram&&options.demo_protected)
 const file_name='adminpanelaz_demo_'+(++counter)+'.tar.gz'+(encrypted?'.enc':'')
 const components=['panel']
 if(options.include_configs)components.push('configs')
 if(options.include_awg2_backup)components.push('awg2')
 const a={file_name,...archiveMeta(options),origin:options.before_update?"update":options.imported?"imported":"manual",size_bytes:154216+(components.length-1)*32768,created_at:clock(),components,encrypted,summary:'Учётные записи и клиенты'}
 if(!options.imported&&options.send_to_telegram){
  a.delivery=[{name:file_name,delivered:true}]
  if(options.include_antizapret_backup)a.delivery.push({name:'backup-'+node.id+'-'+counter+'.tar.gz',delivered:!options.demo_vpn_failure})
 }
 if(components.length>1){a.node_name=node.name;a.restore_node_id=node.id}
 snapshots.set(file_name,{...capturePanel(),layers:captureLayers(node.id,components)})
 backups.unshift(a)
 const limit=options.before_update?backups.length:prefs.retention_count
 for(const old of backups.filter(x=>!x.pinned).slice(limit)){
  snapshots.delete(old.file_name)
  backups.splice(backups.indexOf(old),1)
 }
 return archivePreview(a)
}
function restorePanel(id,options={}){
 const data=snapshots.get(id)
 if(!data)return fault('Снимок не найден в текущем сеансе демо')
 const copy=structuredClone(data)
 const layers=copy.layers||{}
 const apply=Object.keys(layers).length&&!options.skip_node_layers
 const target=apply?nodes.find(n=>n.id===options.node_id):null
 if(apply&&(!target||target.node_kind==='proxy'||activeHa(target)?.role==='replica'||!copy.nodes.some(n=>n.id===target.id)||('awg2' in layers&&!target.awg2_installed)))return fault('Выберите доступный VPN-узел')
 const snapshot_id='point-'+(++counter)
 const point=capturePanel()
 if(target){
  if(layers.configs)Object.assign(nodeState(target).files,layers.configs)
  if(layers.awg2)settings.set(target.id+':/awg2/relay-state',layers.awg2)
 }
 recoveryPoints.unshift({snapshot_id,created_at:clock(),size_bytes:154216,components:['panel']})
 snapshots.set(snapshot_id,point)
 if(recoveryPoints.length>3)snapshots.delete(recoveryPoints.pop().snapshot_id)
 const selected=node.id
 for(const [dest,src] of [[users,copy.users],[lists,copy.lists],[nodes,copy.nodes],[tags,copy.tags]])dest.splice(0,dest.length,...src)
 node=nodes.find(x=>x.id===selected)||nodes[0]
 return {message:'Данные демо восстановлены',snapshot_id}
}
function seedArchives(){
 backup()
 Object.assign(backups[0],{origin:'auto',created_at:date(-2)})
 seed['/backups/settings'].last_auto_backup_at=date(-2)
}
// Client addresses are independent of proxy monitoring links and destination changes.
const remotesByVpn=new Map([
 [1,{hosts:['192.0.2.74','edge.example.test','backup.example.test'],apply_to_wireguard:false}],
 [2,{hosts:['192.0.2.75'],apply_to_wireguard:false}]
])
const allowedByVpn=new Map()
// Model a snapshot per member, including partial replication and targeted retries.
const azCopies=new Map()
function azPublish(local,retryId){
 const group=demoGroups.find(g=>g.primary_node_id===node.id)
 const ids=group?groupMembers(group):[node.id]
 const rows=ids.map((id,i)=>{
  const member=nodes.find(x=>x.id===id)
  const previous=local.azReport?.find(r=>r.id===id)
  if(retryId&&id!==retryId&&previous)return previous
  const state=i&&group.sync_mode!=='auto'?'manual':!member||member.status==='offline'||(i===1&&!retryId&&window.azScenario==='replica')?'failed':'done'
  if(state==='done'){
   azCopies.set(id,{...local.az})
   const target=perNode.get(id)
   if(target){target.az={...local.az};target.azPending=false;target.azBefore=null}
  }
  return {id,name:member?.name||String(id),role:i?'Реплика':group?'Основной':'Узел',state}
 })
 local.azReport=rows
 return rows
}
function nodeState(node){
 const local=perNode.get(node.id)??{files:{...files},providers:structuredClone(providers),az:{
  ...Object.fromEntries(azConfig.schema.map(f=>[f.key,f.default])),
  telegram_include:'y',cloudflare_include:'y',amazon_include:'y',google_include:'y',hetzner_include:node.id===1?'y':'n',
  ssh_protection:'y',attack_protection:'y',scan_protection:'y',flood_protection:'y',restrict_forward:'y',
  ANTIZAPRET_ADBLOCK:'y',clear_dns_cache:'y',OPENVPN_BACKUP_UDP:'y',WIREGUARD_BACKUP:'y',
  ANTIZAPRET_WARP:'3',WARP_PROTECTION:'y',warp_endpoint:'192.0.2.18:2408',WARP_MTU:'1380',reconnect_warp:'y',
  openvpn_host:'ovpn'+node.id+'.example.test',wireguard_host:'wg'+node.id+'.example.test'
 }}
 if(!perNode.has(node.id)&&azCopies.has(node.id))local.az={...azCopies.get(node.id)}
 perNode.set(node.id,local)
 return local
}
function infrastructure(p,m,b,q,s,c){
 const [,area,key,sub,arg]=p.split('/'),id=Number(key),n=nodes.find(x=>x.id===id)
 const local=nodeState(node)
 const prefix=/^\/(warper|awg2|dns-|openvpn-|routing|configs\/openvpn)/.test(p)?node.id+':':''
 function value(path){
  const k=prefix+path
  if(!settings.has(k))settings.set(k,structuredClone({...schema('GET',path),...seed[path]}))
  return settings.get(k)
 }
 if(area==='security'){
  const preview=securityPreview(p,m,b,value)
  if(preview!==undefined)return preview
 }
 if(p==='/security/portal-publish-status'){
  const pub=window.relayPublication??{domain:'panel.example.test',mode:'nginx',portal:true,portalHost:'portal.example.test',port:'443'}
  const supported=pub.mode==='nginx',ready=supported&&pub.portal
  return {...s,panel_domain:pub.domain,portal_domain:pub.portal?pub.portalHost:'',portal_access_url:ready?'https://'+pub.portalHost+(+pub.port===443?'':':'+pub.port)+'/p/':'',portal_ready:ready,portal_vhost_ok:ready,portal_cert_ok:ready,portal_mode_supported:supported,active_publish_mode:pub.mode,warnings:!supported&&pub.portal?['Готовность портала подтверждается только для Nginx.']:[]}
 }
 if(area==='settings'&&['telegram','admin-notify'].includes(key))return telegramDesk(p,m,b)
 if(area==='awg2')return awgDesk(p,m,b,value)
 if(area==='warper')return warpDesk(p,m,b,q,value)
 const ovResult=ovDemo(p,m,b,q)
 if(ovResult!==undefined)return ovResult
 if(p==='/dns-servers'||p==='/dns-aaaa'){
  if(node.node_kind==='proxy')return fault('Выберите VPN-узел',409)
  const data=value(p)
  if(m==='GET')return data
  if(activeHa(node)?.role==='replica')return fault('Настройка доступна на основном узле',409)
  if(p==='/dns-servers'){
   const custom=structuredClone(data.custom)
   for(const k of ['antizapret','vpn']){
    if(b[k]==='custom'){
     const list=b.custom?.[k]
     const error=dnsAddressErrors(list).find(Boolean)
     if(error)return fault(error)
     custom[k]=list.map(x=>x.trim())
    }else if(!Number.isInteger(b[k])||!data[k+'_options'].some(x=>Number(x.value)===b[k]))return fault('Режим DNS недоступен на узле')
   }
   const full=b.vpn==='custom'?'custom':b.vpn===1&&b.antizapret!==1?b.antizapret:2
   Object.assign(data,{custom,antizapret:String(b.antizapret),vpn:String(b.vpn),applied_antizapret:String(b.antizapret),applied_vpn_dns:String(full),restarted:['kresd@1','kresd@2']})
  }else{
   if(!['antizapret','vpn'].includes(b.target)||typeof b.nodata!=='boolean'||data[b.target]==='custom')return fault('Проверьте режим AAAA')
   data[b.target]=b.nodata?'nodata':'zero'
  }
  const group=demoGroups.find(x=>x.primary_node_id===node.id)
  if(group)for(const replica of groupMembers(group))if(replica!==node.id)settings.set(replica+':'+p,structuredClone(data))
  return data
 }
 if(area==='nodes'&&key==='sync-groups')return demoHa(p,m,b)
 const routingResult=routeDemo(p,m,b,local)
 if(routingResult!==undefined)return routingResult
 const other=extra(p,m,b,q,s,c,value,local)
 if(other!==undefined)return other
 for(const [path,items] of Object.entries(resources)){
  if(p!==path&&!p.startsWith(path+'/'))continue
  if(p===path){
   if(m==='GET')return items
   const item={...s,...b,created_at:clock(),id:++counter}
   if(area==='unlock-codes')Object.assign(item,{code:'DEMO-'+counter,revoked:false,revoked_at:null,redemption_count:0,exhausted:false,max_redemptions:b.max_redemptions||1,target_user_name:users.find(u=>u.id===b.target_user_id)?.username,redemptions:[]})
   if(area==='unlock-codes')items.unshift(item);else items.push(item);return item
  }
  const i=items.findIndex(x=>x.id===Number(p.slice(path.length+1).split('/')[0]))
  if(i<0)break
  if(m==='DELETE'){items.splice(i,1);return ok}
  if(p.endsWith('/revoke'))Object.assign(items[i],{revoked:true,revoked_at:clock()})
  if(m==='POST'&&area==='nodes')return task(sub)
  return Object.assign(items[i],b)
 }
 if(p==='/nodes/update-roll'&&m==='POST'){
  const result={succeeded:[],failed:[],skipped:[]}
  for(const id of new Set(b.node_ids)){
   const target=nodes.find(x=>x.id===id)
   if(!target||target.is_local||target.node_kind==='proxy')continue
   const info={node_name:target.name,node_id:id}
   if(watchOffline(target)||window.watchMode==='empty'||target.status!=='online'){
    result.failed.push({...info,error:'Нет связи'})
    fleetRecord(target,'Обновление не выполнено · нет связи','error','update')
   }else{
    result.succeeded.push(info)
    fleetUpdate(target)
   }
  }
  return task('rolling_update',result)
 }
 if(p==='/nodes/mtls/status')return {ready:true,writable:true}
 if(p==='/nodes'&&m==='POST'){
  const item={...s,...b,is_local:false,status:'online',id:++counter,created_at:clock(),updated_at:clock(),agent_version:'1.18.4'}
  item.ssh_key_configured=b.transport==='ssh';item.mtls_enabled=b.transport==='mtls'
  nodes.push(item);lists.push([]);fleetRecord(item,'Узел добавлен');return item
 }
 if(area==='nodes'&&n){
  if(sub==='activate'){if(n!==node)fleetRecord(n,'Выбран активным');node=n;return {node,active:true,ha:activeHa(node)}}
  if(!sub&&m==='DELETE'){
   if(n.is_local)return fault('Локальный узел нельзя удалить')
   if(activeHa(n))return fault('Сначала исключите узел из HA-группы')
   fleetRecord(n,"Узел удалён");const i=nodes.indexOf(n);nodes.splice(i,1);lists.splice(i,1);if(node===n)node=nodes[0];return ok
  }
  if(!sub||sub==='transport'&&!arg){
   if(m==='GET')return n
   Object.assign(n,b)
   if(b.transport){
    n.mtls_enabled=b.transport==='mtls'
    if(b.transport==='ssh')n.ssh_key_configured=true
   }
   fleetRecord(n,b.transport?'Способ связи · '+b.transport.toUpperCase():'Настройки изменены')
   listFor(n).forEach(describe);return n
  }
  if(sub==='updates'||sub==='update'){
   if(watchOffline(n)||window.watchMode==='empty'||n.status!=='online'){fleetRecord(n,'Нет связи с узлом','error','update');return fault('Нет связи с узлом',503)}
   const agent={version:'1.18.5-demo',updates_available:!n.demo_updated,local_hash:n.demo_updated?'demo-b':'demo-a',remote_hash:'demo-b',commits_behind:n.demo_updated?0:1}
   if(sub==='updates')return {node_id:id,agent}
   fleetUpdate(n)
   return {...ok,node_id:id,restarting:false,before:agent,after:{updates_available:false},errors:[]}
  }
  if(sub==='health'){
   const status=watchOffline(n)?'offline':window.watchMode==='empty'?'unknown':n.status
   if(status==='online')n.last_seen_at=clock()
   fleetRecord(n,'Проверка связи · '+({online:'в сети',offline:'нет связи',unknown:'нет данных'}[status]),status==='online'?'ok':status==='unknown'?'unknown':'error','check')
   return {...s,...ok,status,online:status==='online',node_id:id,agent_version:n.agent_version}
  }
  if(m==='POST'&&['restart-agent','rotate-key'].includes(sub)){
   if(watchOffline(n)){fleetRecord(n,'Агент недоступен','error','service');return fault('Нет связи с узлом',503)}
   fleetRecord(n,sub==='restart-agent'?'Перезапуск агента':'Замена ключа','ok','service')
   return {...s,...ok,node_id:id,restarting:sub==='restart-agent'}
  }
  if(sub==='remote-hosts'){
   if(n.node_kind==='proxy')return fault('Выберите VPN-узел')
   const saved=remotesByVpn.get(id)??{hosts:[],apply_to_wireguard:false}
   if(m==='GET')return {node_id:id,...saved}
   if(activeHa(n)?.role==='replica')return fault('Изменения доступны на основном узле',409)
   if(arg==='allow-first'&&m==='POST'){
    const host=saved.hosts[0]
    if(!host)return fault('Сохраните первый адрес')
    const allowed=allowedByVpn.get(id)??new Set()
    const added=!allowed.has(host)
    allowed.add(host);allowedByVpn.set(id,allowed)
    if(added)fleetRecord(n,'Адрес добавлен в allow-ips · '+host)
    return {added,host}
   }
   if(m==='PUT'){
    const hosts=b.hosts.map(h=>h.trim()).filter(Boolean)
    if(hosts.length>8||new Set(hosts.map(h=>h.toLowerCase())).size!==hosts.length)return fault('Допустимо до 8 разных адресов')
    if(hosts.some(h=>h.length>253||h.split('.').some(part=>!/^(?!-)[a-z0-9-]{1,63}(?<!-)$/i.test(part))))return fault('Укажите IPv4 или домен без порта и протокола')
    const result={hosts,apply_to_wireguard:!!b.apply_to_wireguard}
    remotesByVpn.set(id,result);fleetRecord(n,'Сохранены адреса подключения OpenVPN')
    return {node_id:id,...result}
   }
  }
  if(sub==='proxy'){
   const proxy=value('/nodes/'+id+'/proxy/status')
   if(m==='PUT'&&arg==='destination'){
    n.destination_ip=b.destination_ip
    fleetRecord(n,'Изменён адрес назначения прокси')
   }
   return {...proxy,installed:true,active:true,destination_ip:n.destination_ip??null,persisted:true}
  }
 }
 if(area==='edit-files'&&key){
  const valid=k=>Object.hasOwn(files,k)
  const copyTo=(n,changes)=>{
   if(!perNode.has(n.id))perNode.set(n.id,{...structuredClone(local),files:{...files}})
   Object.assign(perNode.get(n.id).files,changes)
  }
  if(key==='transfer'){
   if(!b.file_keys?.length||!b.file_keys.every(valid))return fault('Выберите файлы',400)
   const targets=nodes.filter(n=>n.node_kind!=='proxy'&&n.id!==node.id&&(b.all_online?n.status==='online':b.target_node_ids?.includes(n.id)))
   if(!targets.length)return fault('Выберите VPN-узел',400)
   const changes=Object.fromEntries(b.file_keys.map(k=>[k,b.content_overrides?.[k]??local.files[k]]))
   const per_node=targets.map((n,i)=>{
    const row={node_id:n.id,node_name:n.name,transferred_files:[]}
    if(n.status!=='online')return {...row,status:'skipped',error:'Нет связи с узлом'}
    if(b.demo_partial&&i===targets.length-1)return {...row,status:'failed',error:'Демо · узел не ответил при записи. Повторите перенос на этот узел.'}
    copyTo(n,changes)
    return {...row,status:'success',transferred_files:b.file_keys,doall_output:b.run_doall?'Правила применены':null}
   })
   const count=status=>per_node.filter(r=>r.status===status).length
   const complete=count('success')===targets.length
   return {...s,success:complete,message:complete?(b.run_doall?'Файлы перенесены и применены':'Файлы перенесены'):'Перенос завершён с замечаниями',source_node_name:node.name,files:b.file_keys,per_node,nodes_success:count('success'),nodes_failed:count('failed'),nodes_skipped:count('skipped'),total_transferred:count('success')*b.file_keys.length}
  }
  if(key!=='batch'&&!valid(key))return fault('Файл недоступен',404)
  if(m==='GET')return {key,content:local.files[key]}
  const changes=key==='batch'?b.files:{[key]:b.content}
  if(!changes||Object.entries(changes).some(([k,text])=>!valid(k)||typeof text!=='string'))return fault('Проверьте выбранные файлы',400)
  for(const [k,text] of Object.entries(changes)){
   if(!k.endsWith('_ips'))continue
   const bad=text.split('\n').findIndex(line=>{
    const ip=line.split('#')[0].trim()
    if(!ip)return false
    const parts=ip.split('/')
    return parts.length>2||parts[0].split('.').length!==4||parts[0].split('.').some(v=>!/^\d{1,3}$/.test(v)||+v>255)||(parts.length===2&&!/^([1-9]|[12]\d|3[0-2])$/.test(parts[1]))
   })
   if(bad>=0)return fault('Строка '+(bad+1)+' · укажите IPv4 или подсеть /1–/32',400)
  }
  Object.assign(local.files,changes)
  const ha=activeHa(node)
  if(ha?.role==='primary'&&ha.sync_mode==='auto')for(const n of nodes)if(n.id!==node.id&&n.status==='online'&&activeHa(n)?.sync_group_id===ha.sync_group_id)copyTo(n,changes)
  return b.run_doall?task('doall'):ok
 }

 if(p==='/routing/overview'){
  const total=sum(local.providers,x=>x.enabled?x.cidr_count:0)
  return {...s,timestamp:clock(),providers:local.providers,route_stats:{...s.route_stats,config_include_total:total,result_route_ips_count:total,result_route_ips_exists:!!total}}
 }
 if(key==='providers'&&area==='routing'){
  const item=local.providers.find(x=>x.filename===decodeURIComponent(sub))
  if(!item)return fault('Список не найден',404)
  Object.assign(item,b);item.cidr_count=routeLines(item).length
  return {...ok,...item}
 }
 if(p==='/routing/antizapret-settings/retry'&&m==='POST'){
  if(b.primary!==node.id||local.azPending||!local.azReport?.some(r=>r.id===b.id&&r.state==='failed'&&r.role==='Реплика')||!demoGroups.some(g=>g.primary_node_id===node.id&&g.replica_node_ids.includes(b.id)))return fault('Состав группы или настройки изменились',409)
  return {report:azPublish(local,b.id)}
 }
 if(p==='/routing/antizapret-settings'){
  if(m==='GET')return {...ok,node_id:node.id,node_name:node.name,settings:local.az,schema:azConfig.schema,needs_apply:!!local.azPending,before:local.azBefore,report:local.azReport,restart_keys:azConfig.restart}
  if(activeHa(node)?.role==='replica')return fault('Изменения доступны на основном узле',409)
  const edits={}
  for(const [k,v] of Object.entries(b)){
   const f=azConfig.schema.find(x=>x.key===k)
   if(!f)return fault('Неизвестный параметр')
   const val=typeof v==='boolean'?(v?'y':'n'):String(v).trim()
   if(f.type==='flag'&&!['y','n'].includes(val)||f.type==='choice'&&!f.options.some(x=>x.value===val))return fault('Проверьте значение '+f.title)
   if(f.type==='number'&&val&&(!/^\d+$/.test(val)||+val<f.min||+val>f.max))return fault('MTU WARP должен быть от 1280 до 1420')
   if(k==='warp_endpoint'&&val&&(!/^[\w.-]+:\d{1,5}$/.test(val)||+val.split(':')[1]>65535||+val.split(':')[1]<1))return fault('Укажите адрес WARP и порт от 1 до 65535')
   if(k.endsWith('_host')&&val&&!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$|^\[[a-f0-9:.]+\]$/i.test(val))return fault('Введите имя узла или IP без порта и протокола')
   if(val!==local.az[k])edits[k]=val
  }
  const keys=Object.keys(edits)
  if(keys.length&&!local.azBefore)local.azBefore={...local.az}
  if(keys.length)local.azReport=null
  Object.assign(local.az,edits)
  if(keys.length)local.azPending=Object.keys(local.az).some(k=>local.az[k]!==local.azBefore[k])
  return {...ok,message:'Настройки сохранены в демо',changes:keys.length,needs_apply:!!local.azPending,antizapret_restarted:keys.some(k=>azConfig.restart.includes(k))}
 }
 if(p==='/site-diagnostics/run')return diagnosticsReport(b.ids)
 if(p==='/site-diagnostics/close-ip-access'){
  if(window.relayCheckMode!=='warning')return fault('Доступ уже ограничен')
  window.relayCheckMode='normal'
  return {success:true,changed:true,status:'ok',message:'Доступ по IP закрыт',check:diagnosticsReport().results.find(x=>x.id==='firewall')}
 }
 if(p==='/system/update/server-config')return serverPreview(m,b)
 if(p==='/backups/settings'&&m==='PATCH'){
  const prefs=value(p)
  for(const field of Object.keys(prefs))if(!['backup_password_set','last_auto_backup_at'].includes(field)&&field in b)prefs[field]=b[field]
  if(typeof b.demo_protected==='boolean')prefs.backup_password_set=b.demo_protected
  return prefs
 }
 if(p==='/backups/metadata'&&m==='PATCH'){
  const entry=backups.find(a=>a.file_name===b.file_name)
  if(!entry)return fault('Копия не найдена')
  Object.assign(entry,archiveMeta(b))
  return archivePreview(entry)
 }
 if(p==='/backups')return backups.map(archivePreview)
 if(p==='/backups/create')return backup(b,value('/backups/settings'))
 if(p==='/backups/restore')return restorePanel(b.file_name??q.get('file_name'),b)
 if(p==='/backups/pre-restore')return recoveryPoints.map(archivePreview)
 if(area==='backups'&&key==='pre-restore'&&arg==='restore'){
  const id=decodeURIComponent(sub)
  return recoveryPoints.some(point=>point.snapshot_id===id)?restorePanel(id,{skip_node_layers:true}):fault('Точка отката не найдена')
 }
 if(area==='backups'&&m==='DELETE'){
  const point=key==='pre-restore',list=point?recoveryPoints:backups
  const name=decodeURIComponent(point?sub:key)
  const i=list.findIndex(x=>(point?x.snapshot_id:x.file_name)===name)
  if(i<0)return fault('Копия не найдена')
  if(list[i].pinned)return fault('Сначала открепите архив')
  list.splice(i,1);snapshots.delete(name);return ok
 }
 if(p==='/feature-toggles'){
  for(const item of toggles)item.enabled=b.toggles?.[item.key]??item.enabled
  const enabled_count=toggles.filter(x=>x.enabled).length
  return {items:toggles,context:{token:tgConfig.bot_token_set,remote:nodes.some(n=>!n.is_local),limits:users.some(u=>u.traffic_limit_bytes>0),proxy:!!window.relayProxyEnabled},presets:moduleCatalog.presets,groups:{panel:{label:'Панель',description:'Доступные разделы',badge:''}},total:toggles.length,enabled_count,disabled_count:toggles.length-enabled_count}
 }
 if(p==='/feature-modules')return {...s,settings_tabs:moduleTabs,features:Object.fromEntries(toggles.map(x=>[x.key,x.enabled]))}
 if(area==='portal'&&['users','clients'].includes(key)){
  const owner=key+'-'+sub
  if(arg==='revoke'){links.set(owner,null);return ok}
  if(arg!=='rotate'&&links.get(owner))return links.get(owner)
  if(m==='GET'&&links.has(owner))return fault('Ссылка отозвана',410)
  const token='link-'+(++counter)
  const link={token,...(key==='users'?{kind:'user',user_id:Number(sub)}:{kind:'client',client_name:sub}),url:location.href.split('#')[0]+'#/p/'+token,revoked:false}
  links.set(owner,link);return link
 }
 if(area==='public'&&key==='portal')return publicPortal(sub,arg,b)
 if(p.endsWith('link-code'))return {code:'DEMO-'+(++counter),expires_in_seconds:300}
 if(p==='/stream-ticket')return {ticket:'demo',expires_in_seconds:60}
 if(p==='/auth/login/json'||p==='/auth/refresh')return {access_token:'demo',token_type:'bearer'}
 if(p==='/auth/logout')return ok
 if(p==='/settings'&&m!=='GET'){
  for(const field of ['theme','timezone','noc_daily_time','noc_weekly_time','noc_weekly_dow']){
   if(Object.hasOwn(b,field))users[0][field]=b[field]
  }
  if(typeof b.relay_totp==='boolean')users[0].totp_enabled=b.relay_totp
  if(typeof b.relay_telegram==='boolean')users[0].telegram_id=b.relay_telegram?'69999':null
 }
 if(seed[p]||settings.has(prefix+p)||(['PATCH','PUT'].includes(m)&&schema('GET',p)&&!Array.isArray(schema('GET',p)))){
  return Object.assign(value(p),b)
 }
 if(m==='POST'&&s&&Object.hasOwn(s,'task_id')&&!p.startsWith('/users/')){notice('Сценарий демо · на сервере ничего не изменено');return task(p)}
}

// Scoped fixtures for public demo links. Never substitute someone else's profile.
const portalRenewals=new Map(),portalDismissed=new Set()
function publicPortal(token,action,body){
 const example=['demo','demo-expired','demo-blocked','demo-offline','demo-limit','demo-empty','demo-banner'].includes(token)
 const owner=[...links].find(([,link])=>link?.token===token)?.[0]
 if(!example&&!owner)return fault('Ссылка недоступна',410)
 const accounts=all().filter(x=>owner==='clients-'+encodeURIComponent(x.client_name)||owner==='users-'+x.owner_id)
 const first=accounts[0]
 if(!example&&!first)return fault('Профиль не найден',404)
 const renewed=portalRenewals.get(token)
 const suspended=token==='demo-blocked'||(!example&&blocked(first))
 const expired=!renewed&&token==='demo-expired'
 const limited=!renewed&&token==='demo-limit'
 if(action==='redeem'){
  if(!example||suspended)return fault('Продление недоступно',400)
  if(renewed)return fault('Этот ключ уже использован',400)
  if(body.code!=='RELAY-30')return fault('Ключ не найден. Проверьте ввод.',400)
  const until=date(expired||limited?30:60)
  portalRenewals.set(token,until)
  return {access_until:until,protocols_applied:['openvpn','wireguard','amneziawg2']}
 }
 if(action==='banner'){portalDismissed.add(token);return {ok:true}}
 const access_until=renewed||date(expired?-1:30)
 const state=suspended?'suspended':expired?'expired':limited?'traffic_limit':null
 function client(name,id,protocols,x){
  const used=x?x.used:limited?100*GB:24*GB,limit=x?x.limit:100*GB
  const stop=x?blocked(x):suspended,until=x?x.cert_expires_at:access_until
  const status={status:stop||limited?'blocked':expired?'expired':'active',status_label:stop?'Заблокирован':limited?'Лимит исчерпан':expired?'Истёк':'Активен',expires_at:until,expires_label:until?'':'Бессрочно',traffic_used_bytes:used,traffic_limit_bytes:limit,traffic_label:human(used)+(limit?' / '+human(limit):'')}
  const files=protocols.flatMap(vpn_type=>['AZ','VPN'].flatMap(route=>(vpn_type==='openvpn'?['both','udp','tcp']:[null]).map(transport=>{
   const filename=route+'-'+name+(transport&&transport!=='both'?'-'+transport:'')+(transport?'.ovpn':'.conf')
   const file_id=[id,vpn_type,filename].join('-')
   const download_url='https://panel.example.test/api/public/portal/'+encodeURIComponent(token)+'/download?file_id='+encodeURIComponent(file_id)
   return {file_id,vpn_type,filename,label:route,client_name:name,transport,download_url,openvpn_import_url:transport?'openvpn://import-profile/'+download_url:undefined}
  })))
  return {client_name:name,node_id:id,status,protocols,files}
 }
 const base={brand_title:'Relay VPN',unlock_codes_enabled:example&&!suspended,app_links:portalAppLinks()}
 if(!example){
  const entry=x=>client(x.client_name,x.node_id,x.vpn_type==='wireguard'?['wireguard','amneziawg']:[x.vpn_type],x)
  if(owner.startsWith('clients-'))return {...base,kind:'client',...entry(first)}
  return {...base,kind:'user',nodes:nodes.filter(n=>accounts.some(x=>x.node_id===n.id)).map(n=>({node_id:n.id,label:n.portal_label||n.name,clients:accounts.filter(x=>x.node_id===n.id).map(entry)}))}
 }
 const list=token==='demo-empty'?[]:[{node_id:1,label:'Амстердам',clients:[client('alex-router',1,['openvpn','wireguard','amneziawg','amneziawg2']),client('alex-phone',1,['wireguard','amneziawg'])]}]
 if(list.length&&token!=='demo-offline')list.push({node_id:2,label:'Франкфурт',clients:[client('alex-laptop',2,['openvpn','wireguard'])]})
 return {...base,kind:'user',nodes:list,servers_unavailable:token==='demo-offline',closed_access:state?{state,access_until}:null,
  portal_banner:token==='demo-banner'&&!portalDismissed.has(token)?{text:'Сегодня с 23:00 до 23:15 возможны короткие перерывы связи.'}:null}
}
