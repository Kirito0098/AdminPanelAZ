// The demo lives in one tab. All mutations affect fixtures only.
const GiB=2**30, all=()=>lists.flat(), owned=u=>all().filter(x=>x.owner_id===u.id)
const listFor=n=>lists[nodes.indexOf(n)]
const clock=()=>new Date().toISOString()
const logs=[], tasks=new Map(), settings=new Map()
const ok={success:true,ok:true,message:'Готово в демо'}
const fault=(detail,status=400)=>Response.json({detail},{status})
const sum=(a,f)=>a.reduce((r,x)=>r+f(x),0)
const tags=[{id:1,name:'Команда',color:'#ff8848'},{id:2,name:'Личные',color:'#58bfa2'}]
const removed=[], backups=[], presets=[{id:1,name:'Стандарт',created_at:date(-5),node_ids:[1],protocols:['wireguard'],config_count:1,config_quota:3,access_days:30,traffic_limit_bytes:100*GiB,is_default:true}]
let cooldownHours=24
const requests=users.slice(1,4).map((u,i)=>({id:i+1,user_id:u.id,request_type:'extend_access',status:'pending',telegram_id:String(70000+i),telegram_username:u.username,telegram_name:u.username,requested_count:1,created_at:date(-i/3),user_note:'Можно продлить доступ?'}))
function record(action,details='',user_id=null){
 logs.unshift({id:++counter,actor_username:'admin',username:'admin',action,details,user_id,created_at:clock(),timestamp:clock(),success:true})
}
function task(type,result={}){
 const task_id=String(++counter)
 tasks.set(task_id,{task_id,task_type:type,status:'completed',progress_percent:100,progress_stage:'Готово',result,...ok})
 return {...ok,task_id,queued:true,status_url:'/tasks/'+task_id}
}
function describe(x){
 const n=nodes.find(n=>n.id===x.node_id)
 x.node_label=x.node_name=n.name
 x.owner_username=users.find(u=>u.id===x.owner_id)?.username??null
 x.profile_files=profileFiles(x)
 return x
}
function addConfig(n,b){
 const ttlDays=({'30m':1/48,'2h':1/12,'6h':1/4,'7d':7})[b.ttl]
 const days=b.cert_expire_days??ttlDays??365
 const x=describe({id:++counter,created_at:clock(),tags:[],updated_at:clock(),node_id:n.id,local_ip:'10.10.0.'+(counter%250+1),owner_id:b.owner_id??1,client_name:b.client_name,vpn_type:b.vpn_type,description:b.description,device:b.device??'',os:b.os??'',ttl:b.ttl,expires_at:ttlDays?date(ttlDays):null,cert_expire_days:days,cert_days_left:days,cert_expires_at:date(days),used:0,limit:null,offline:true})
 listFor(n).unshift(x)
 return x
}
function drop(x){
 const a=lists.find(l=>l.includes(x))
 if(a){removed.push({...traffic(x,30),node_id:x.node_id});a.splice(a.indexOf(x),1)}
}
function edit(x,op,b){
 if(op==='delete')return drop(x)
 if(['block_temp','block_perm','unblock'].includes(op)){
  x.blocked=op!=='unblock';x.blockDays=op==='block_temp'?b.block_days||b.days:null
 }
 if(b.owner_id!==undefined)x.owner_id=b.owner_id
 if(b.device!==undefined||b.os!==undefined){
  for(const item of lists.find(l=>l.includes(x)))if(item.client_name===x.client_name){
   item.device=b.device??item.device
   item.os=b.os??item.os
  }
 }
 if(b.description!==undefined)x.description=b.description
 const days=b.renew_cert_days??b.cert_expire_days
 if(days)Object.assign(x,{cert_days_left:days,cert_expire_days:days,cert_expires_at:date(days)})
 x.updated_at=clock()
 return describe(x)
}
function blocked(x){return !!(x.blocked||users.find(u=>u.id===x.owner_id)?.suspended_at)}
function online(x){return watchConnected(x)}
function baseOnline(x){const u=users.find(u=>u.id===x.owner_id);return !x.offline&&!blocked(x)&&u?.is_active!==false&&!(Date.parse(u?.access_until)<Date.now())}
function plan(u){
 if(u.client_base_name&&u.relay_plan)return u.relay_plan
 const a=owned(u)
 return {client_base_name:u.client_base_name||a[0]?.client_name||u.username,node_ids:[...new Set(a.map(x=>x.node_id))],desired_protocols:[...new Set(a.map(x=>x.vpn_type))],plan_config_indexes:[...new Set(a.map(x=>x.slot||1))]}
}
// Match the assigned name × node × protocol, not every config owned by the user.
function planIndex(plan,x){
 if(!plan.node_ids.includes(x.node_id)||!plan.desired_protocols.includes(x.vpn_type))return
 return plan.plan_config_indexes.find(i=>(plan.client_base_name+(i===1?'':'-'+i)).toLowerCase()===x.client_name.toLowerCase())
}
function deletionPlan(u){
 const configs=owned(u),p=u.client_base_name?u.relay_plan:null
 if(configs.length&&u.client_base_name&&(!p||p.client_base_name!==u.client_base_name||
  !p.node_ids.length||!p.desired_protocols.length||!p.plan_config_indexes.length))return null
 const remove=[],transfer=[]
 for(const x of configs)(p&&planIndex(p,x)?remove:transfer).push(x)
 const signature=JSON.stringify([remove,transfer].map(group=>group.map(x=>[x.id,x.node_id,x.vpn_type,x.client_name])))
 return {remove,transfer,signature}
}
function provision(u,b){
 const base=b.client_base_name||u.username
 const wanted=[]
 const indexes=b.plan_config_indexes??Array.from({length:b.config_count??1},(_,i)=>i+1)
 for(const slot of indexes)
 for(const n of nodes.filter(n=>b.node_ids.includes(n.id)))for(const vpn_type of b.protocols){
  const client_name=base+(slot===1?'':'-'+slot)
  const x=owned(u).find(x=>x.node_id===n.id&&x.vpn_type===vpn_type&&x.client_name===client_name)??addConfig(n,{owner_id:u.id,vpn_type,client_name})
  x.slot=slot;wanted.push(x)
 }
 if(b.confirm_deletions)owned(u).filter(x=>!wanted.includes(x)).forEach(drop)
 u.client_base_name=base;u.provision_state='ok'
 u.relay_plan={client_base_name:base,node_ids:b.node_ids,desired_protocols:b.protocols,plan_config_indexes:indexes}
}
function userAction(u,action,b){
 if(u.id===1&&['suspend','delete'].includes(action))return fault('Выберите абонента')
 if(action==='extend')u.access_until=new Date(Math.max(Date.now(),Date.parse(u.access_until)||0)+86400000*b.days).toISOString()
 if(action==='suspend'||action==='resume')Object.assign(u,{suspended_at:action==='suspend'?clock():null,suspend_reason:b.reason||null,suspend_reason_visible:b.show_reason})
 if(action==='set_traffic_limit')u.traffic_limit_bytes=b.traffic_limit_bytes
 if(action==='delete'){
  for(let i=requests.length-1;i>=0;i--)if(requests[i].user_id===u.id)requests.splice(i,1)
  users.splice(users.indexOf(u),1)
 }
 if(action==='reset'){owned(u).forEach(x=>x.used=0);u.traffic_counter_reset_at=clock()}
 record(action,u.username,u.id)
 return u
}
function traffic(x,days){
 const total_bytes=x.used,total_received=Math.floor(x.used/4),total_sent=x.used-total_received
 const row={owner_id:x.owner_id,owner_username:x.owner_username,is_active:online(x),common_name:x.client_name,protocol_type:x.vpn_type,total_bytes,total_received,total_sent,period_bytes:Math.round(total_bytes*days/30),daily:Array.from({length:Math.min(90,days)},(_,i)=>({date:date(i-days+1).slice(0,10),bytes:Math.round(total_bytes/30)})),traffic_period:Math.round(total_bytes*days/30),period_received:Math.round(total_received*days/30),period_sent:Math.round(total_sent*days/30),total_sessions:x.used?x.id%50+1:0,first_seen_at:x.created_at,last_seen_at:online(x)?clock():date(-1)}
 for(const k of ['total_bytes','total_received','total_sent']){
  row[k+'_vpn']=Math.floor(row[k]*.7);row[k+'_antizapret']=row[k]-row[k+'_vpn']
 }
 return row
}
const samples=[['router','OpenWrt'],['laptop','macOS'],['phone','iOS'],['phone','Android'],['desktop','Linux'],['laptop','Windows'],['tablet','iPadOS']]
all().forEach((x,i)=>{[x.device,x.os]=samples[(x.id%100-1)%7];describe(x);x.blocked=i%17===8;x.used=(1+i*31%94)*GiB;x.limit=i%5===3?null:100*GiB;x.period=30;x.offline=i%3===2;x.tags=i%4?[]:[tags[i%8?0:1]]})
// Three complete plans, each with a single logical device. Preserve existing
// transfer totals and the first configuration ID for the client directory.
for(const [login,servers,vpns] of [
 ['alex',[1,3],['openvpn','amneziawg2']],
 ['anna',[1],['openvpn','wireguard']],
 ['denis',[1,3],['openvpn']]
]){
 const u=users.find(v=>v.username===login),before=owned(u),base=before[0]
 const bytes=sum(before,c=>c.used),rest=bytes-base.used
 for(const x of before.slice(1)){
  const list=lists[x.node_id-1]
  list.splice(list.indexOf(x),1)
 }
 const pairs=servers.flatMap(id=>vpns.map(vpn=>[id,vpn]))
 pairs.slice(1).forEach(([node_id,vpn_type],i)=>{
  const id=before[i+1]?.id??++counter
  const used=Math.floor(rest*(i+1)/ (pairs.length-1))-Math.floor(rest*i/(pairs.length-1))
  lists[node_id-1].push(describe({...base,id,node_id,vpn_type,used,local_ip:'10.'+node_id+'.1.'+(u.id*5+i),offline:true,tags:[...base.tags]}))
 })
}
// Freeze the seeded assignments before manual creation, reassignment or import.
for(const u of users){
 const base=owned(u)[0]?.client_name
 if(!base)continue
 const assigned=owned(u).filter(x=>x.client_name===base)
 u.relay_plan={client_base_name:base,node_ids:[...new Set(assigned.map(x=>x.node_id))],
  desired_protocols:[...new Set(assigned.map(x=>x.vpn_type))],plan_config_indexes:[1]}
}
users.slice(1,65).forEach((u,i)=>u.telegram_id=String(70000+i))
record('create','Тестовая конфигурация',2)
function operate(p,m,b,q,s,c){
 const [,area,key,sub,arg,last]=p.split('/'),id=Number(key),u=users.find(u=>u.id===id),x=c.find(x=>x.id===id)
 const days=(area==='traffic' && q.has('from') && q.has('to') && Math.max(1,1+Math.round((Date.parse(q.get('to'))-Date.parse(q.get('from')))/86400000))) || Number.parseInt(q.get('period')||q.get('range')||q.get('period_days')||'30')||30
 if(area==='tasks')return tasks.get(key)??fault('Задача не найдена',404)
 if(p==='/configs/assignable')return all().map(x=>({...x,owner_is_admin:x.owner_id===1}))
 if(p==='/configs/quota')return {used:c.length,limit:500,remaining:500-c.length,unlimited:false,can_create:true}
 if(p==='/configs/profile-files')return Object.fromEntries(c.map(x=>[x.id,x.profile_files]))
 if(p==='/configs/export')return new Response(['client_name,vpn_type,owner_id',...c.map(x=>[x.client_name,x.vpn_type,x.owner_id].join(','))].join('\r\n'),{headers:{'Content-Type':'text/csv'}})
 if(p==='/configs/import'){
  const lines=(b.file||'').trim().split(/\r?\n/),cols=lines.shift().split(',')
  if(!cols.includes('client_name')||!cols.includes('vpn_type'))return fault('Нужны столбцы client_name и vpn_type')
  const result={total:lines.length,succeeded:[],failed:[]}
  for(const line of lines){
   const parts=line.split(','),name=parts[cols.indexOf('client_name')],type=parts[cols.indexOf('vpn_type')]
   if(!/^[a-zA-Z0-9_-]+$/.test(name||'')||!protocols.includes(type)||c.some(x=>x.client_name===name&&x.vpn_type===type))result.failed.push({client_name:name,error:'Дубликат или неверный формат'})
   else result.succeeded.push(addConfig(node,{client_name:name,vpn_type:type,owner_id:Number(parts[cols.indexOf('owner_id')])||1}))
  }
  return {...ok,result,message:'Добавлено '+result.succeeded.length+' из '+result.total}
 }
 if(sub==='profile-file'||area==='configs'&&p.includes('/download'))return new Response('# RELAY DEMO · Тестовый файл без ключей\n# '+(x?.client_name||'demo'))
 if(p==='/configs'){
  const filter=q.getAll('tag_ids').map(Number)
  if(m==='GET')return filter.length?c.filter(x=>x.tags.some(t=>filter.includes(t.id))):c
  if(!/^[a-zA-Z0-9_.-]+$/.test(b.client_name||''))return fault('Проверьте имя клиента')
  if(c.some(x=>x.client_name===b.client_name&&x.vpn_type===b.vpn_type))return fault('Такой клиент уже существует',409)
  return addConfig(node,b)
 }
 if(p==='/configs/bulk'){
  const selected=c.filter(x=>b.config_ids?.includes(x.id)||x.tags.some(t=>b.tag_ids?.includes(t.id)))
  selected.forEach(x=>edit(x,b.operation,b))
  return task('configs_bulk',{total:selected.length,succeeded:selected.map(x=>({id:x.id,client_name:x.client_name})),failed:[]})
 }
 if(area==='configs'&&x&&!sub)return edit(x,m==='DELETE'?'delete':'update',b)||ok
 if(area==='config-tags'&&key==='configs'){
  const item=c.find(x=>x.id===Number(sub));return item.tags=tags.filter(t=>b.tag_ids.includes(t.id))
 }
 if(area==='config-tags'&&m==='DELETE')all().forEach(x=>x.tags=x.tags.filter(t=>t.id!==id))
 if(p==='/client-access/policies'){
  const out={}
  for(const x of c){
   const count=({1:1,7:7,30:30,90:90,all:120}[b.traffic_period]||30)
   const used=x.used*count/30
   ;(out[x.client_name]??={})[x.vpn_type]={node_id:x.node_id,node_name:x.node_name,is_blocked:blocked(x),block_mode:blocked(x)?x.blockDays?'temp':'permanent':'none',blocked_days_left:x.blockDays,block_duration_days:x.blockDays,traffic_consumed_bytes:x.used,traffic_consumed_human:human(x.used),traffic_display_bytes:used,traffic_display_human:human(used),traffic_display_udp_human:human(used*.7),traffic_display_tcp_human:human(used*.3),traffic_limit_bytes:x.limit,traffic_limit_human:x.limit?human(x.limit):null,traffic_limit_period_days:x.period,access_days_left:x.cert_days_left,access_until:'access_until' in x?x.access_until:x.cert_expires_at}
  }
  return out
 }
 if(area==='client-access'){
  const target=b.node_id&&sub.startsWith('disconnect')?nodes.find(n=>n.id===b.node_id):node
  const a=(target?listFor(target):[]).filter(x=>x.client_name===(b.client_name||decodeURIComponent(sub))&&x.vpn_type===key&&(sub!=='disconnect-session'||x.id===b.client_id))
  for(const x of a){
   if(sub.endsWith('block'))edit(x,sub==='unblock'?'unblock':sub==='temp-block'?'block_temp':'block_perm',b)
   if(sub.startsWith('disconnect'))x.offline=true
   if(sub==='set-expiry')edit(x,'',{cert_expire_days:b.days+(b.extend?x.cert_days_left:0)})
   if(sub==='clear-traffic-limit')x.limit=null
   if(sub==='set-traffic-limit'){x.limit=b.limit_value*({MB:2**20,TB:2**40}[String(b.limit_unit).toUpperCase()]||GiB);x.period=b.limit_period_days}
   if(arg==='access-until')x.access_until=b.access_until
  }
  return a.length?{...ok,access_until:b.access_until}:fault('Клиент не найден',404)
 }
 if(p==='/users'&&m==='GET')return users.map(u=>{
  const deletion=deletionPlan(u),desired=plan(u),configs=owned(u)
  return {...u,relay_config_count:configs.length,relay_has_plan:!!u.client_base_name,
   relay_delete:deletion&&{remove:deletion.remove.length,transfer:deletion.transfer.length,signature:deletion.signature},
   plan_node_ids:desired.node_ids,plan_protocols:desired.desired_protocols,plan_config_count:new Set(configs.map(x=>x.client_name)).size,
   online:configs.some(online),traffic_consumed_bytes:sum(configs,x=>x.used)}
 })
 if(area==='users'&&m==='POST'&&[undefined,'provisioned','from-existing'].includes(key)){
  if(users.some(u=>u.username===b.username))return fault('Это имя уже занято',409)
  const a={role:'user',theme:'dark',is_active:true,created_at:clock(),panel_login_enabled:true,must_change_password:!!settings.get('/settings/self-service')?.require_password_change,...b,id:++counter}
  users.push(a)
  if(key==='provisioned')provision(a,b)
  for(const x of all().filter(x=>b.config_ids?.includes(x.id)))edit(x,'',{owner_id:a.id})
  record('create',a.username,a.id)
  return key?{user:{...a,...plan(a)},assigned_config_ids:b.config_ids,...task('provision')}:a
 }
 if(p==='/users/bulk'){
  const ids=[...new Set(b.user_ids)],failed=[]
  let unlimited=0
  if(b.action==='extend'&&(!Number.isInteger(b.days)||b.days<1||b.days>3650))return fault('Введите целое число дней от 1 до 3650.')
  if(b.action==='delete'&&(b.confirm_count!==ids.length||b.confirm_phrase!=='УДАЛИТЬ'))return fault('Подтвердите удаление выбранных абонентов.')
  for(const user_id of ids){
   const target=users.find(v=>v.id===user_id)
   if(target&&b.action==='extend'&&!target.access_until){unlimited++;continue}
   if(!target||target.id===1){
    failed.push({user_id,username:target?.username,error:target?'Собственную запись нельзя изменять массово.':'Абонент не найден.'})
    continue
   }
   if(b.action==='delete'){
    const planned=!!target.client_base_name
    const deletion=deletionPlan(target)
    if(!deletion||b.relay_delete_versions?.[user_id]!==deletion.signature){
     failed.push({user_id,username:target.username,error:'Состав конфигов изменился или неизвестен. Обновите список и проверьте план.'})
     continue
    }
    // Same deletion and session cleanup as an individual account. Bulk transfers always block access.
    const result=operate('/users/'+user_id,'DELETE',{blockTransferred:true},new URLSearchParams({delete_configs:String(planned)}),s,c)
    if(result instanceof Response)failed.push({user_id,username:target.username,error:'Удалить запись нельзя.'})
   }else userAction(target,b.action,b)
  }
  const warnings=unlimited?['Бессрочных абонентов пропущено · '+unlimited]:[]
  return {...s,total:ids.length,succeeded:ids.length-failed.length-unlimited,failed,warnings}
 }
 if(p==='/users/telegram-linked')return users.filter(u=>u.telegram_id)
 if(key==='requests'&&area==='users'){
  if(!sub)return requests.filter(r=>!q.get('status')||r.status===q.get('status'))
  if(sub==='cooldown'){
   if(arg==='release'){const item=requests.find(x=>x.telegram_id===b.telegram_id);if(item)item.released=true;return ok}
   if(m==='PUT')cooldownHours=Number(b.hours)
   const blocked=requests.filter(r=>!r.released&&r.status==='rejected'&&Date.parse(r.reviewed_at)+cooldownHours*3600000>Date.now()&&r.telegram_name.includes(q.get('q')||'')).map(r=>({...r,name:r.telegram_name,rejected_at:r.reviewed_at,until:new Date(Date.parse(r.reviewed_at)+cooldownHours*3600000).toISOString()}))
   return {blocked,total:blocked.length,hours:cooldownHours}
  }
  if(sub==='count')return {count:requests.filter(r=>r.status==='pending').length}
  const r=requests.find(r=>r.id===Number(sub))
  if(r){
   r.status=arg==='approve'?'approved':'rejected';r.reviewed_at=clock();r.reject_reason=b.reason
   if(arg==='approve'&&b.access_until){const owner=users.find(u=>u.id===r.user_id);owner.access_until=b.access_until;record('extend',owner.username,owner.id)}
   else if(arg==='approve')userAction(users.find(u=>u.id===r.user_id),'extend',{days:b.extend_days||b.days||30})
   return r
  }
 }
 if(area==='users'&&u){
  if(!sub&&['PATCH','DELETE'].includes(m)){
   if(id===1&&(m==='DELETE'||b.is_active===false||b.panel_login_enabled===false))return fault('Нельзя удалить или отключить собственную запись',400)
   if(u.role==='admin'&&(m==='DELETE'||b.role==='user')&&!users.some(x=>x.id!==id&&x.is_active&&x.role==='admin'))return fault('Нужен хотя бы один активный администратор',400)
   if(b.telegram_id&&users.some(x=>x.id!==id&&x.telegram_id===b.telegram_id))return fault('Этот Telegram ID уже используется',409)
  }
  if(!sub&&['PATCH','DELETE'].includes(m)){
   const removing=m==='DELETE',transfer=q.get('delete_configs')==='false'
   const planned=!!u.client_base_name
   if(removing&&transfer&&planned)return fault('Передача доступна только без плана',409)
   const deletion=removing&&planned?deletionPlan(u):null
   if(removing&&planned&&!deletion)return fault('Не удалось определить состав плана.',409)
   if(removing||b.panel_login_enabled===false||b.is_active===false){
    for(let i=sessions.length-1;i>=0;i--)if(sessions[i].username===u.username&&!sessions[i].is_current)sessions.splice(i,1)
   }
   if(removing){
    for(const config of owned(u)){
     if(deletion?.transfer.includes(config))edit(config,'block_perm',{owner_id:1})
     else if(transfer)edit(config,b.blockTransferred||blocked(config)?'block_perm':'',{owner_id:1})
     else drop(config)
    }
    return userAction(u,'delete',b)
   }
   const fields={role:'Роль',telegram_id:'Привязка Telegram',is_active:'Активность',panel_login_enabled:'Вход в панель',must_change_password:'Сброс пароля'}
   for(const [k,label] of Object.entries(fields)){
    if(!Object.hasOwn(b,k)||k!=='must_change_password'&&u[k]===b[k])continue
    const action=k==='role'?(b[k]==='admin'?'Администратор':'Пользователь'):k==='must_change_password'?'':b[k]?'Включено':'Выключено'
    record('panel_update',label+(action?' · '+action:''),id)
   }
  }
  if(!sub)return Object.assign(u,b)
  if(sub==='history')return logs.filter(l=>l.user_id===id)
  if(sub==='config-access'){if(b.config_groups)u.grants=b.config_groups;return {...ok,config_groups:u.grants||[]}}
  if(['resume','suspend','extend','traffic-counter'].includes(sub))return userAction(u,arg||sub,b)
  if(sub==='configs'){
   const item=owned(u).find(x=>x.id===Number(arg))
   if(!item)return fault('Нет конфигурации',404)
   if(last==='files')return {files:item.profile_files}
   edit(item,m==='DELETE'?'delete':b.op,b);return ok
  }
  if(sub==='provisioning'){
   const a=plan(u)
   if(m==='GET'){
    const configs=[...new Set(owned(u).map(x=>x.client_name))].map(name=>({name,nodes:owned(u).filter(x=>x.client_name===name).map(x=>({...x,blocked:blocked(x),config_id:x.id}))}))
    return {...s,user:{...u,...a,traffic_consumed_bytes:sum(owned(u),x=>x.used),online:owned(u).some(online)},has_plan:u.provision_state!=='unmanaged'&&!!a.node_ids.length,desired:a,suggested:{...a,protocols:a.desired_protocols},configs,last_task:null,grace_hold:null}
   }
   const index=Math.max(0,...a.plan_config_indexes)+1
   if(m==='DELETE'){
    if(!u.client_base_name||!u.relay_plan)return fault('Нет плана',409)
    owned(u).filter(x=>planIndex(a,x)===Number(last)).forEach(drop)
    a.plan_config_indexes=a.plan_config_indexes.filter(i=>i!==Number(last))
   }else provision(u,arg==='configs'?{...a,protocols:a.desired_protocols,plan_config_indexes:[...a.plan_config_indexes,index]}:b)
   return {user:{...u,...plan(u)},index,...task('provision')}
  }
  if(sub==='stats'){
   const rows=owned(u).map(x=>({...x,...traffic(x,days)})),totals={...s.totals}
   for(const r of rows){
    const weights=r.daily.map((_,i)=>10+Math.round(25*(1+Math.sin(i*1.72+r.id)))+((i*71+r.id*13)%37))
    const total=weights.reduce((a,b)=>a+b,0)
    let acc=0,sent=0,received=0
    for(const [i,p] of r.daily.entries()){
     acc+=weights[i]
     const a=Math.round(r.period_sent*acc/total),b=Math.round(r.period_received*acc/total)
     p.sent=a-sent;p.bytes=p.sent+b-received;sent=a;received=b
    }
    r.period_bytes=sent+received
   }
   for(const k in totals)totals[k]=sum(rows,r=>r['total_'+k]??r[k]??0)
   totals.period_bytes=totals.period_sent+totals.period_received
   return {user_id:id,period_days:days,rows,totals}
  }
 }
 if(p==='/messages/threads')return threads.filter(t=>(!q.get('unread')||t.unread_count)&&t.username.toLowerCase().includes((q.get('q')||'').toLowerCase())&&(!q.get('before_last_message_id')||t.last_message_id<Number(q.get('before_last_message_id')))).slice(0,Number(q.get('limit'))||50)
 if(p==='/messages/unread-count')return {count:sum(threads,t=>t.unread_count)}
 if(area==='messages'&&u){
  const messages=chats[id]??=[]
  let t=threads.find(t=>t.user_id===id)
  if(sub==='read'){const marked=t?.unread_count||0;if(t)t.unread_count=0;messages.forEach(x=>x.read_by_admin_at=clock());if(marked && typeof window.dispatchEvent==='function')window.dispatchEvent(new Event('relay-read'));return {marked}}
  if(sub==='unread')return {count:t?.unread_count||0}
  if(m==='GET')return messages.filter(x=>!q.get('before_id')||x.id<Number(q.get('before_id'))).slice(-(Number(q.get('limit'))||100))
  const message={id:++counter,text:b.text,direction:'out',created_at:clock(),admin_id:1}
  messages.push(message)
  if(t)threads.splice(threads.indexOf(t),1)
  threads.unshift({user_id:id,username:u.username,last_text:b.text,last_at:message.created_at,last_direction:'out',last_message_id:message.id,unread_count:0})
  return {message,delivered:false,warning:'Сообщение осталось в демо'}
 }
 if(area==='traffic'){
  const rows=window.watchMode==='empty'?[]:c.map(x=>traffic(x,days)),client=q.get('client'),a=c.find(x=>x.client_name===client && (!q.get('protocol')||q.get('protocol')==='all'||q.get('protocol')===x.vpn_type))
  if(key==='overview'){
   const summary={...s.summary,users_count:c.length,active_users_count:c.filter(online).length}
   for(const k in summary)if(/^(total|period)_/.test(k))summary[k]=sum(rows,r=>r[k]||0)
   return {rows,summary,node_id:node.id,node_name:node.name,period_mode:q.get('period')||'30d',timestamp:clock(),retention_days:90}
  }
  if(key==='never-connected-clients'){
   const rows=c.filter(x=>!x.used&&!online(x)&&!x.traffic_counter_reset_at).map(x=>({common_name:x.client_name,protocol_type:x.vpn_type,created_at:x.created_at,config_id:x.id,owner_username:x.owner_username}))
   return {rows,summary:{rows_count:rows.length,users_count:new Set(rows.map(r=>r.common_name)).size},timestamp:clock()}
  }
  if(key==='active-clients'){
   const active=c.filter(online)
   return {active_clients:active.map(x=>x.client_name),active_clients_by_protocol:Object.fromEntries(protocols.map(proto=>[proto,active.filter(x=>x.vpn_type===proto).map(x=>x.client_name)])),node_id:node.id,node_name:node.name,timestamp:clock()}
  }
  if(key==='reset'){c.filter(x=>b.scope==='all'||x.vpn_type===b.scope).forEach(x=>{x.used=0;x.traffic_counter_reset_at=clock()});return ok}
  if(key==='deleted-clients'){
   const deleted=removed.filter(x=>x.node_id===node.id)
   return {rows:deleted,summary:{users_count:deleted.length,rows_count:deleted.length,total_bytes:sum(deleted,x=>x.total_bytes)}}
  }
  if(key==='delete-deleted-client'){const i=removed.findIndex(x=>x.node_id===node.id&&x.common_name===b.client_name);if(i>=0)removed.splice(i,1);return ok}
  if(key==='chart'){
   const span=q.get('range')==='1h'?1/24:days
   const end=q.get('to')?Date.parse(q.get('to'))+86399999:+now
   const labels=Array.from({length:24},(_,i)=>new Date(end+(i-23)*span*3600000).toISOString())
   let total=Math.round(sum(c.filter(x=>(!client||x.client_name===client)&&(!q.get('protocol')||q.get('protocol')==='all'||x.vpn_type===q.get('protocol'))),x=>x.used)*span/30)
   const spike=sampleClients[1]
   const adjust=spike&&(!client||a===spike)&&c.includes(spike)&&(!q.get('protocol')||q.get('protocol')==='all'||spike.vpn_type===q.get('protocol'))&&end===+now&&clientSignals(spike).some(h=>h.kind==='volume')
   const hourly=adjust&&sampleActivity(spike).hours
   if(adjust&&span===1/24)total+=hourly.at(-1)-Math.round(spike.used/720)
   const points=labels.map((_,i)=>{
    const special=adjust&&span===1?Math.round(spike.used/30):0
    return Math.round((total-special)*(1+.55*Math.sin(i*Math.PI/4))/24)+(special?hourly[i]:0)
   })
   const series=f=>points.map(x=>Math.round(x*f))
   return {...s,labels:labels.map(x=>x.slice(5,16).replace('T',' ')),timestamps:labels,client,range:q.get('range'),total,total_vpn:total*.7,total_antizapret:total*.3,vpn_bytes:series(.7),antizapret_bytes:series(.3),openvpn_bytes:series(a?+(a.vpn_type==='openvpn'):.5),wireguard_bytes:series(a?+(a.vpn_type==='wireguard'):.3),amneziawg2_bytes:series(a?+(a.vpn_type==='amneziawg2'):.2)}
  }
  if(key==='client-sessions'&&a){
   if(clientSignals(a).length)return {...s,client,...activitySessions(a)}
   const ip='198.51.100.'+(a.id%250+1),virtual=a.local_ip
   return {...s,client,total_sessions:1,unique_sources:1,sources_total:1,unique_virtual_addresses:1,by_source:[{client_ip:ip,is_active:online(a),sessions_count:1,virtual_addresses:[virtual],total_bytes:a.used,last_seen_at:online(a)?clock():date(-1)}],recent_sessions:[{profile:a.vpn_type,real_address:ip,virtual_address:virtual,connected_since_at:date(-.02),duration_seconds:1728,is_active:online(a),bytes_received:a.used/4,bytes_sent:a.used*.75,total_bytes:a.used}]}
  }
 }
 if(p.endsWith('-history')&&area==='monitoring'){
  const period=q.get('period')||'24h'
  const span=parseInt(period)*(period.endsWith('h')?1/24:1)
  const target=key==='panel-resource-history'?nodes[0]:node
  const load=watchLoad(target)
  const current=snapshot(q)
  const points=Array.from({length:48},(_,i)=>{
   const wave=(i-47)*(.32+Math.log1p(span)*.13)
   const cpu_percent=Math.min(100,Math.round(load.cpu_percent+9*Math.sin(wave)+5*Math.sin(2.4*wave)))
   const count=(n,k)=>Math.round(n*(1+.19*Math.sin(wave*k)+.1*Math.sin(wave*3)))
   const openvpn=count(current.total_connected_openvpn,1),wireguard=count(current.total_connected_wireguard,1.3),amneziawg2=count(current.total_connected_amneziawg2,1.7)
   return {timestamp:new Date(Date.now()+86400000*span*(i-47)/47).toISOString(),cpu_percent,memory_percent:load.memory_percent+(i%6-5),memory_used_mb:Math.round((load.memory_percent+(i%6-5))*81.92),memory_total_mb:8192,disk_percent:32,openvpn,wireguard,amneziawg2,total:openvpn+wireguard+amneziawg2,backend_cpu_percent:cpu_percent/3,backend_memory_mb:218+i,nginx_memory_mb:72,watchdog_memory_mb:25,backend_rss_mb:137+i,backend_workers:2,total_panel_memory_mb:315+i,host_cpu_percent:cpu_percent,host_memory_percent:load.memory_percent+(i%6-5),host_disk_percent:32}
  })
  const gaps=window.watchMode==='fault'?points.splice(21,5).map(p=>p.timestamp):[]
  if(window.watchMode==='empty')points.length=0
  return {...s,node_id:target.id,node_name:target.name,gaps,points,period:q.get('period')||'24h',scope:q.get('scope')||'node',sample_count:points.length}
 }
 if(p==='/monitoring/panel-resource-current')return {...s,timestamp:clock(),host_hostname:nodes[0].name,host_uptime:'12 д. 4 ч.',host_cpu_percent:23,host_memory_percent:45,host_memory_total_mb:8192,host_memory_used_mb:3686,host_disk_percent:32,backend_cpu_percent:6,backend_rss_mb:184,nginx_memory_mb:72,watchdog_memory_mb:25,backend_memory_mb:265,total_panel_memory_mb:362,backend_workers:2}
 if(p==='/server-monitor/metrics')return {...s,...watchLoad(node),memory_used:watchLoad(node).memory_percent*.08*GiB,memory_total:8*GiB,disk_percent:32,hostname:node.name,load_average:{load_1m:.48,load_5m:.51,load_15m:.37},uptime:vpnUptime(node),timestamp:clock()}
 if(p==='/server-monitor/interfaces')return {interfaces:['eth0','wg0','tun0']}
 if(p==='/server-monitor/bandwidth'){const iface=q.get('iface')||'eth0',range=q.get('range_key')||'1h',scale=({wg0:.64,tun0:.32})[iface]||1
  const span=(parseInt(range)||1)*(range.endsWith('m')?60000:range.endsWith('d')?86400000:3600000)
  const timestamps=Array.from({length:48},(_,i)=>new Date(Date.now()+span*(i-47)/47).toISOString())
  return {...s,labels:timestamps.map(t=>t.slice(11,16)),timestamps,iface,range,rx_mbps:timestamps.map((_,i)=>scale*(20+10*Math.sin(i))),tx_mbps:timestamps.map((_,i)=>scale*(50+20*Math.cos(i)))}}
 if(p==='/settings/restart-service' && m==='POST'){
  if(window.watchMode==='fault')return fault('Узел не подтвердил перезапуск. Восстановите штатный режим через ДЕМО.',503)
  record('restart',node.name+' · '+b.service_name)
  return {message:'Демо · перезапуск смоделирован, служба работает'}
 }
 if(p==='/logs/action-logs/export')return actionCsv()
 if(p==='/monitoring/incidents')return {generated_at:clock(),items:window.watchMode==='fault'?[{id:'demo',kind:'service',severity:'warning',title:'Хельсинки не отвечает',detail:'В Амстердаме остановлена служба WireGuard.',at:clock()}]:[]}
 if(p==='/logs/actions')return watchJournal()
 return infrastructure(p,m,b,q,s,c)
}
