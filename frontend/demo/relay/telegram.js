// Relay only. No chat delivery or persistence of bot credentials.
users[0].telegram_id='69999'
const tgConfig={
 bot_username:'relay_demo_bot',bot_token_set:true,chat_ids:['69999'],chat_id:'69999',interactive_enabled:true,auth_max_age_seconds:300,
 mini_app_url:'https://panel.example.test/api/tg-mini',notify_enabled:true,notify_on_backup:true,
 webhook_registered:true,webhook_secret_set:true,webhook_set_at:date(-2),webhook_error:'',
 oidc_enabled:true,oidc_client_id:'10000001',oidc_client_secret_set:true,oidc_callback_url:'https://panel.example.test/api/auth/telegram/oidc/callback',oidc_trusted_origin:'https://panel.example.test',legacy_login_enabled:false,auth_method:'oidc',login_ready:true,
 bot_command_rate_max:15,bot_command_rate_window_seconds:60,bot_command_rate_limit_enabled:true,
 relay_node_ids:[],relay_nodes:[],relay_last_ok_at:'',relay_last_error:'',relay_last_node:'',relay_check:[],accept_access_requests:true,pending_request_cap:50
}
const tgNotify={...tgCatalog,recipient_user_ids:[],recipient_user_ids_all:true,node_offline_grace_seconds:180}
function telegramDesk(p,m,b){
 const t=tgConfig,n=tgNotify
 if(p.endsWith('/test')||p.includes('/test-')){
  const report=p.includes('noc-'),daily=b.period==='daily'
  const title=n.events.find(e=>e.key===b.event)?.label||(report?(daily?'Ежедневная сводка':p.endsWith('image')?'Недельный отчёт · изображение':'Еженедельная сводка'):'Тестовое сообщение')
  const to=p==='/settings/telegram/test'?t.chat_ids.join(', '):users.filter(u=>u.role==='admin'&&u.telegram_id&&(n.recipient_user_ids_all||n.recipient_user_ids.includes(u.id))).map(u=>u.username).join(', ')
  if(typeof window.dispatchEvent==='function'&&typeof CustomEvent==='function')window.dispatchEvent(new CustomEvent('relay-telegram-preview',{detail:{bot:t.bot_username,title,to,report,daily,event:b.event}}))
  return {message:'Демо · проверка выполнена локально. Сообщения не отправлялись.'}
 }
 if(p==='/settings/admin-notify'){
  if(m==='PATCH'){
   if(b.events)for(const e of n.events)if(typeof b.events[e.key]==='boolean')e.enabled=b.events[e.key]
   for(const k of ['recipient_user_ids','recipient_user_ids_all','node_offline_grace_seconds'])if(k in b)n[k]=b[k]
  }
  return {...n,demoRecipients:users.filter(u=>u.role==='admin'&&u.is_active&&u.telegram_id&&(n.recipient_user_ids_all||n.recipient_user_ids.includes(u.id))).map(u=>u.username),notify_enabled:t.notify_enabled,bot_token_set:t.bot_token_set,telegram_id:users[0].telegram_id||''}
 }
 t.relay_nodes=nodes.filter(x=>!x.is_local&&x.node_kind!=='proxy').map(x=>({id:x.id,name:x.name,unavailable_reason:x.status==='online'?null:'Нет связи'}))
 if(p.endsWith('/relay')){
  const ids=b.node_ids||[]
  if(ids.some(id=>!t.relay_nodes.some(x=>x.id===id&&!x.unavailable_reason)))return fault('Выбранный узел недоступен',409)
  t.relay_node_ids=ids
  t.relay_check=ids.map(id=>({id,name:nodes.find(x=>x.id===id).name,ok:true,error:''}))
  t.relay_last_node=t.relay_check[0]?.name||''
  t.relay_last_ok_at=ids.length?clock():''
  const direct=!ids.length&&t.bot_token_set&&t.interactive_enabled
  Object.assign(t,{webhook_registered:direct,webhook_secret_set:direct,webhook_set_at:direct?clock():''})
 }else if(p.includes('/webhook')){
  if(t.relay_node_ids.length&&m==='POST')return fault('Сначала отключите связь через узел',409)
  t.webhook_registered=m==='POST'
  t.webhook_secret_set=t.webhook_registered
  t.webhook_set_at=t.webhook_registered?clock():''
 }else if(m==='PATCH'){
  for(const k of ['bot_username','auth_method','auth_max_age_seconds','oidc_client_id','interactive_enabled','accept_access_requests','pending_request_cap','bot_command_rate_max','bot_command_rate_window_seconds','bot_command_rate_limit_enabled','notify_enabled','notify_on_backup','chat_ids','chat_id'])if(k in b)t[k]=b[k]
  if(b.interactive_enabled===false)Object.assign(t,{webhook_registered:false,webhook_set_at:''})
  if(Array.isArray(b.chat_ids))t.chat_id=b.chat_ids.join(',')
  t.oidc_enabled=t.auth_method==='oidc'
  t.legacy_login_enabled=t.auth_method==='legacy'
  t.login_ready=!!(t.bot_token_set&&t.bot_username&&(t.legacy_login_enabled||t.oidc_enabled&&t.oidc_client_id&&t.oidc_client_secret_set))
 }
 return t
}
