// Display production metadata with synthetic networks only.
const providers=Object.entries(routeCatalog).map(([filename,info],i)=>{
 const networks=info.category==='custom'?['203.0.113.0/24']:i<2?[['192.0.2.0/24','198.51.100.0/24'][i]]:
  Array.from({length:3+(i*37)%120},(_,j)=>'198.18.'+i+'.'+(2*j)+'/31')
 return {...info,filename,enabled:i<2,has_source:true,cidr_count:networks.length,content:networks.join('\n')}
})
const resources={'/config-tags':tags,'/users/presets':presets,'/alert-rules':[],'/unlock-codes':[]}
resources['/unlock-codes'].push(...['NORD','TEAM','WEST','TEST'].map((tag,i)=>({
 id:800+i,code:'DEMO-'+tag,created_at:date(-5-i),grant_days:[30,90,7,14][i],
 protocols:i===1?['openvpn','amneziawg2']:['openvpn'],mode:i===1?'multi':'single',max_redemptions:i===1?5:1,
 code_expires_at:date(15+i),target_user_id:i===0?2:null,target_user_name:i===0?'alex':null,allowed_client_names:i===2?['anna-macbook']:[],
 revoked_at:i===3?date(-1):null,redemptions:i===1||i===2?[{id:1,node_name:'Амстердам',client_name:i===1?'alex-router':'anna-macbook',redeemed_at:date(-2)}]:[]
})))
const toggles=Object.entries({routing:'Маршрутизация',openvpn:'OpenVPN',warper:'AZ-WARP',awg2:'AWG 2.0',telegram:'Telegram',proxy_nodes:'Прокси',edit_files:'Редактор файлов',client_portal:'Портал',unlock_codes:'Коды доступа'}).map(([key,label])=>({key,label,env_key:key.toUpperCase(),group:'panel',icon:'',description:label,default:true,enabled:true,resource_impact_level:'low',resource_impact_label:'Низкая',resource_savings:''}))
const dns=[
 ['Для России','MSK-IX, NSDI, BI.ZONE, ТТК и международные DNS'],
 ['Международные DNS','Cloudflare, Quad9, Control D и UltraDNS'],
 ['Яндекс','DNS с поддержкой EDNS Client Subnet'],
 ['Google','DNS с поддержкой EDNS Client Subnet'],
 ['AdGuard','Фильтрация рекламы, трекеров и фишинга'],
 ['GeoHide','Дополнительное проксирование для части сайтов']
].map(([label,hint],i)=>({value:String(i+1),label,hint}))
const seed={
 '/settings':{theme:'dark',timezone:'Europe/Moscow',antizapret_path:'/demo',include_hosts:'example.org'},
 '/settings/telegram':{bot_username:'relay_demo_bot',bot_token_set:true,chat_ids:['70000'],interactive_enabled:true,auth_max_age_seconds:86400},
 '/settings/vpn-network':{mode_key:'vpn',mode_title:'Через VPN',internal_url:'https://demo.invalid',backend_port:'8000',env_rows:[{label:'HTTPS_PUBLIC_PORT',value:'443'}]},
 '/backups/settings':{auto_backup_days:7,retention_count:5},
 '/dns-servers':{supported:true,antizapret:'1',vpn:'2',custom:{antizapret:[],vpn:[]},antizapret_options:dns,vpn_options:[{value:'1',label:'Использовать DNS AntiZapret'},{value:'2',label:'Разрешить свой DNS на клиенте'}],warnings:[],restarted:[]},
 '/dns-aaaa':{antizapret:'nodata',vpn:'zero',warnings:[]},
 '/awg2/obfuscation':{preset:'default',template:'demo',mtu:1420,params:{Jc:'5',Jmin:'10',Jmax:'50'}},
 '/warper/domains':{domains:[{domain:'example.org'}],user_text:'example.org',lists:{gemini:false}},
 '/warper/settings/mode':{mode:{mode:'warp',fullvpn:false}},
 '/configs/openvpn-group':{group:ALL_GROUP,options:[{key:ALL_GROUP,label:'UDP и TCP'},{key:'GROUP_UDP',label:'Только UDP'},{key:'GROUP_TCP',label:'Только TCP'}]},
 '/security':{portal_link_ttl_days:30,allowed_ips:['192.0.2.1'],whitelist_firewall_applicable:true},
 '/settings/monitor':{enabled:true,interval_seconds:60},
 '/auth/2fa/status':{enabled:false}
}
const perNode=new Map(),links=new Map(),snapshots=new Map()
function backup(){
 const file_name='relay-demo-'+(++counter)+'.zip'
 const a={file_name,size_bytes:154216,created_at:clock(),components:['panel'],summary:'Учётные записи и клиенты'}
 snapshots.set(file_name,structuredClone({users,lists,nodes,tags}))
 backups.unshift(a);return a
}
backup()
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
function infrastructure(p,m,b,q,s,c){
 const [,area,key,sub,arg]=p.split('/'),id=Number(key),n=nodes.find(x=>x.id===id)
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
 const prefix=/^\/(warper|awg2|dns-|openvpn-|routing|configs\/openvpn)/.test(p)?node.id+':':''
 function value(path){
  const k=prefix+path
  if(!settings.has(k))settings.set(k,structuredClone({...schema('GET',path),...seed[path]}))
  return settings.get(k)
 }
 if(p==='/security/portal-publish-status')return {...s,portal_domain:'vpn.example.org',portal_access_url:'https://vpn.example.org/p/',portal_ready:true,portal_mode_supported:true,active_publish_mode:'Nginx',warnings:[]}
 if(area==='warper'){
  if(node.node_kind==='proxy')return fault('Выберите VPN-узел',409)
  const warp=value('/warper/relay-node')
  if(warp.initialized!==true)Object.assign(warp,{initialized:true,active:node.id===1,installed:node.id!==2,log:[]})
  const meta={node_id:node.id,node_name:node.name,node_host:node.host}
  if(key!=='health'&&!warp.installed)return fault('AZ-WARP не установлен на этом узле',409)
  if(key==='toggle'&&m==='POST'){
   warp.active=b.enable??!warp.active
   warp.log.unshift(clock()+' · '+node.name+' · AZ-WARP '+(warp.active?'включён':'выключен'))
  }
  if(['toggle','status','health'].includes(key))return {...ok,...meta,active:warp.active,installed:warp.installed,version:warp.installed?'1.0':null,conflict_antizapret_warp:false,missing_components:[],status:{active:warp.active,installed:warp.installed},message:node.name+' · AZ-WARP '+(warp.active?'включён':'выключен')}
  if(key==='traffic'){
   const period=q.get('period')||'today',factor=({today:1,week:6,month:24,all:75})[period]||1
   const volume=node.id===1?factor:0
   return {...meta,period,data:{period_rx:volume*2862612480,period_tx:volume*482344960}}
  }
  if(key==='logs')return {...meta,lines:warp.log}
 }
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
 if(p==='/edit-files/batch'){Object.assign(local.files,b.files);return b.run_doall?task('doall'):ok}
 if(p==='/edit-files/transfer'){
  const targets=nodes.filter(n=>n.node_kind!=='proxy'&&n!==node&&(b.all_online||b.target_node_ids?.includes(n.id)))
  const per_node=targets.map(n=>{
   if(!perNode.has(n.id))perNode.set(n.id,{...structuredClone(local),files:{...files}})
   for(const k of b.file_keys)perNode.get(n.id).files[k]=b.content_overrides?.[k]??local.files[k]
   return {node_id:n.id,node_name:n.name,status:'success',transferred_files:b.file_keys}
  })
  return {...s,...ok,per_node,nodes_success:targets.length,total_transferred:targets.length*b.file_keys.length}
 }
 if(area==='edit-files'&&Object.hasOwn(local.files,key)){
  if(typeof b.content==='string')local.files[key]=b.content
  return {...ok,key,content:local.files[key]}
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
 if(p==='/backups')return backups
 if(p==='/backups/create')return backup()
 if(area==='backups'&&m==='DELETE'){const i=backups.findIndex(x=>x.file_name===decodeURIComponent(key));if(i>=0)backups.splice(i,1);return ok}
 if(p==='/backups/restore'){
  const a=snapshots.get(b.file_name??q.get('file_name'))
  if(!a)return fault('Выберите локальный снимок демо')
  const copy=structuredClone(a)
  for(const [dest,src] of [[users,copy.users],[lists,copy.lists],[nodes,copy.nodes],[tags,copy.tags]])dest.splice(0,dest.length,...src)
  node=nodes[0];return ok
 }
 if(p==='/feature-toggles'){
  for(const item of toggles)item.enabled=b.toggles?.[item.key]??item.enabled
  const enabled_count=toggles.filter(x=>x.enabled).length
  return {items:toggles,groups:{panel:{label:'Панель',description:'Доступные разделы',badge:''}},total:toggles.length,enabled_count,disabled_count:toggles.length-enabled_count}
 }
 if(p==='/feature-modules')return {...s,features:Object.fromEntries(toggles.map(x=>[x.key,x.enabled]))}
 if(area==='warper'&&key==='domains'&&sub){
  const d=value('/warper/domains')
  if(sub==='text'){d.user_text=b.text;d.domains=b.text.split('\n').filter(Boolean).map(domain=>({domain}))}
  if(sub==='lists')d.lists[arg]=b.enable
  return ok
 }
 if(area==='warper'&&key==='settings'&&m!=='GET'){
  const mode=value('/warper/settings/mode').mode
  if(arg)mode.mode=arg
  else mode[sub]=b.enable??b[sub]
  return ok
 }
 if(area==='awg2'&&key==='obfuscation'&&sub){
  const v=value('/awg2/obfuscation')
  if(sub==='regenerate')v.params.Jc=String(2+counter++%7)
  return Object.assign(v,b)
 }
 if(area==='portal'&&['users','clients'].includes(key)){
  const token=key+'-'+sub
  if(arg==='revoke'){links.delete(token);return ok}
  const link={token,client_name:sub,url:location.href.split('#')[0]+'#/p/'+token,revoked:false}
  links.set(token,link);return link
 }
 if(area==='public'&&key==='portal'){
  const x=all().find(x=>sub==='clients-'+x.client_name||sub==='users-'+x.owner_id)??c[0]
  if(!x)return fault('Нет профилей',404)
  const closed=blocked(x);const status={status:closed?'blocked':'active',status_label:closed?'Заблокирован':'Активен',expires_at:x.cert_expires_at,expires_label:new Date(x.cert_expires_at).toLocaleDateString('ru-RU'),traffic_used_bytes:x.used,traffic_limit_bytes:x.limit,traffic_label:human(x.used)+(x.limit?' / '+human(x.limit):'')}
  return {kind:'client',status,brand_title:'Relay · Демо',node_id:x.node_id,client_name:x.client_name,protocols:[x.vpn_type],unlock_codes_enabled:false,files:x.profile_files.map(f=>({...f,file_id:f.filename,vpn_type:x.vpn_type,label:f.variant,download_url:'/api/configs/'+x.id+'/download'}))}
 }
 if(p.endsWith('link-code'))return {code:'DEMO-'+(++counter),expires_in_seconds:300}
 if(p==='/stream-ticket')return {ticket:'demo',expires_in_seconds:60}
 if(p==='/auth/login/json'||p==='/auth/refresh')return {access_token:'demo',token_type:'bearer'}
 if(p==='/auth/logout')return ok
 if(p==='/settings'&&b.theme)users[0].theme=b.theme
 if(seed[p]||settings.has(prefix+p)||(['PATCH','PUT'].includes(m)&&schema('GET',p)&&!Array.isArray(schema('GET',p)))){
  return Object.assign(value(p),b)
 }
 if(m==='POST'&&s&&Object.hasOwn(s,'task_id')&&!p.startsWith('/users/')){notice('Сценарий демо · на сервере ничего не изменено');return task(p)}
}







