const inbox=['Узел снова в сети','Создана резервная копия','Новая заявка'].map((title,i)=>({
 id:3-i,title,category:['nodes','tasks','requests'][i],level:'info',event_type:'demo',message:['Хельсинки','Тестовый снимок','alex · продление на 30 дней'][i],created_at:date(-i/24),details:[],state:{read:i===1,hidden:false,snoozed_until:null}
}))
const admin={user_id:1,username:'admin',categories:{requests:true,security:true,nodes:true,services:true,tasks:true}}
const bellAdmins=new Map([[1,admin]])
const panelThresholds={cpu_threshold:90,ram_threshold:90,interval_seconds:60,cooldown_minutes:30,sustained_seconds:180}
const sessions=[true,false].map((is_current,i)=>({is_current,session_id:'demo-'+i,username:'admin',remote_addr:'192.0.2.'+(i+1),user_agent:i?'Firefox':'Edge',created_at:date(-i-1),last_seen_at:date(-i/12)}))
// Demo web sign-ins are independent of VPN last_seen_at.
users.forEach((u,i)=>{
 u.totp_enabled=i>0&&i%3===1
 u.panel_last_login=i%11===9?null:date(i===0?-1:i===1?-.04:-(i*7%83)/4)
 u.relay_signins=u.panel_last_login?[u.panel_last_login,date(-30-i%9)]:[]
 if(i===6||i===12)u.panel_login_enabled=false
 if(i===4)u.must_change_password=true
 if([1,3,7].includes(i))sessions.push({session_id:'acct-'+i,username:u.username,is_current:false,user_agent:i===1?'Chrome · Android':'Firefox · Linux',remote_addr:'192.0.2.'+(25+i),created_at:u.panel_last_login,last_seen_at:date(-.02)})
})
nodes.forEach(n=>Object.assign(n,{last_seen_at:clock(),transport:'mtls',mtls_enabled:true}))
users.forEach((u,i)=>{
 u.last_seen_at=i%17===13?null:date(i%9===8?-40:-(i%50)/24)
 if(!i)return
 u.provision_state=i%14===10?'unmanaged':i%21===16?'partial':'ok'
 u.client_base_name=u.provision_state==='unmanaged'?null:owned(u)[0]?.client_name||u.username
 if(i%18===6)u.suspended_at=date(-2)
 if(i%25===15)u.is_active=false
 if(i%4!==2)u.traffic_limit_bytes=(Math.ceil(sum(owned(u),x=>x.used)/(100*GiB))||1)*100*GiB
})
function extra(p,m,b,q,s,c,value,local){
 const [,area,key,sub,arg]=p.split('/')
 if(p==='/notifications/preferences')return admin
 if(p==='/settings/monitor')return Object.assign(panelThresholds,m==='PATCH'?b:{})
 if(p==='/notifications/admins')return {admins:users.filter(u=>u.role==='admin').map(u=>{
  if(!bellAdmins.has(u.id))bellAdmins.set(u.id,{user_id:u.id,categories:{requests:true,security:true,nodes:true,services:true,tasks:true}})
  return Object.assign(bellAdmins.get(u.id),{username:u.username})
 })}
 if(area==='notifications'&&key==='admins')return Object.assign(bellAdmins.get(Number(sub)),b)
 if(p==='/notifications/read'){
  for(const item of inbox)if(!b.category||item.category===b.category)item.state.read=true
  return ok
 }
 if(area==='notifications'&&sub==='state'){
  const item=inbox.find(x=>x.id===Number(key))
  if(item)return {state:Object.assign(item.state,b)}
 }
 if(p==='/notifications'){
  const subscribed=inbox.filter(x=>admin.categories[x.category]!==false),visible=subscribed.filter(x=>!x.state.hidden),unread=visible.filter(x=>!x.state.read).length
  const by_category={}
  for(const k in admin.categories){
   const a=visible.filter(x=>x.category===k)
   by_category[k]={total:a.length,unread:a.filter(x=>!x.state.read).length}
  }
  const items=subscribed.filter(x=>x.state.hidden===q.has('hidden_only')&&(!q.has('unread_only')||!x.state.read)&&(!q.has('category')||q.get('category')===x.category)&&(!q.has('level')||q.get('level')===x.level)&&(!q.has('before_id')||x.id<Number(q.get('before_id')))&&(x.title+x.message).toLowerCase().includes((q.get('q')||'').toLowerCase()))
  return {items,unread_count:unread,pending_requests_count:requests.filter(x=>x.status==='pending').length,counts:{by_category,unread,attention:0,snoozed:0,hidden:subscribed.length-visible.length}}
 }
 if(p==='/security/active-sessions')return sessions
 if(key==='active-sessions'&&m==='DELETE'){const i=sessions.findIndex(a=>a.session_id===sub&&!a.is_current);if(i<0)return fault('Сеанс уже завершён или является текущим',409)
 const [ended]=sessions.splice(i,1)
 record('panel_revoke','Завершён сеанс · '+ended.user_agent,users.find(u=>u.username===ended.username)?.id)
 return ok}
 if(p==='/nodes/transports')return {items:['mtls','ssh','http'].map(id=>({id,label:id.toUpperCase(),available:true}))}
 const demoFingerprint='SHA256:RelayDemoOnly000000000000000000000000000000'
 if(p==='/nodes/ssh-host-key/discover')return {fingerprint:demoFingerprint}
 if(area==='nodes'&&arg==='preflight'){
  const target=nodes.find(x=>x.id===Number(key))
  if(b.transport==='ssh'&&b.ssh_host_key_fingerprint!==demoFingerprint)return {ok:false,requires_host_key_confirmation:true,ssh_host_key_fingerprint:demoFingerprint}
  return {...ok,current:target?.transport,wanted:b.transport}
 }
 if(p==='/alert-rules/metrics')return Object.entries({
  ovpn_online_total:'Подключения OpenVPN',wg_online_total:'Подключения WireGuard',awg2_online_total:'Подключения AmneziaWG 2.0',
  nodes_online:'Узлы в сети',nodes_offline:'Недоступные узлы',node_offline_seconds:'Узел недоступен, с',traffic_collector_lag_seconds:'Нет данных о трафике, с'
 }).map(([id,label])=>({id,label,requires_node:id==='node_offline_seconds'})).concat([
 ['cpu_sustained','CPU за 5 минут, %',true],['disk_free','Свободно на диске, %',true],['ha_error','Ошибки синхронизации HA',true],['cert_days','До истечения сертификата, дней',false],['proxy_offline','Недоступные прокси',false],['connections_drop','Спад подключений, %',false],['backup_age','С последней копии, ч',false]
 ].map(([id,label,requires_node])=>({id,label,requires_node,demo:true})))
 if(p==='/logs/openvpn-sockets')return {timestamp:clock(),sockets:['vpn','antizapret'].map(profile=>({profile,responsive:true,socket_exists:true,socket_path:'/demo/'+profile}))}
 if(p==='/health')return {status:'ok'}
 if(p==='/telegram/bot-info')return {bot_username:'relay_demo_bot',bot_url:'https://demo.invalid/'}
 if(p==='/users/bulk/notify'){
  notice('Локальная проверка · без отправки в Telegram')
  return {...s,...task('notification_preview')}
 }
 if(p==='/routing/cidr-db/status/summary')return {...ok,total_cidrs:sum(local.providers,x=>x.cidr_count)}
 if(p==='/configs/sync')return {...ok,message:'Демо · проверено профилей: '+c.length}
 if(p==='/users/bulk/nodes'||p==='/users/bulk/nodes/preview'){
  const from=nodes.find(n=>n.id===b.node_id),to=b.action==='replace'?nodes.find(n=>n.id===b.to_node_id):from
  if(!from||!to)return fault('Узел не выбран')
  const affected=[]
  for(const u of users.slice(1)){
   if(b.scope?.user_ids&&!b.scope.user_ids.includes(u.id)||b.scope?.q&&!u.username.includes(b.scope.q))continue
   const current=owned(u)
   if(!current.length)continue
   const remove=b.action==='add'?[]:current.filter(x=>x.node_id===from.id)
   const source=b.action==='add'?current:remove
   const add=b.action==='remove'?[]:source.filter((x,i)=>!current.some(y=>y.node_id===to.id&&x.client_name===y.client_name&&x.vpn_type===y.vpn_type)&&i===source.findIndex(y=>y.client_name===x.client_name&&y.vpn_type===x.vpn_type))
   if(!(add.length||remove.length))continue
   affected.push({user_id:u.id,username:u.username,configs_create:add.length,configs_delete:remove.length,expired:Date.parse(u.access_until)<Date.now(),detail:null})
   if(!arg){add.forEach(x=>addConfig(to,x));remove.forEach(drop)}
  }
  return arg?{...s,...b,node_label:from.name,to_node_label:to.name,affected,configs_to_create:sum(affected,x=>x.configs_create),configs_to_delete:sum(affected,x=>x.configs_delete)}:task('bulk_nodes',{affected})
 }
 if(p.endsWith('/access-until/sync-from-owner')){
  const items=c.filter(x=>x.client_name===decodeURIComponent(key))
  items.forEach(x=>x.access_until=users.find(u=>u.id===x.owner_id)?.access_until??null)
  return {...s,client_name:key,targets:items.length,synced:items.length,protocols:items.map(x=>x.vpn_type),access_until:items[0]?.access_until}
 }
}
