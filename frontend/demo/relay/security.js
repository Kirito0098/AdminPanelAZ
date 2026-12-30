// In-memory Relay fixtures. No network delivery or actual secret generation.
const scIP='192.0.2.1'
const scBans=[['198.51.100.27',4,1800],['203.0.113.64',9,7200]].map(([ip,strikes,seconds])=>({ip,strikes,ban_until:Math.floor(Date.now()/1000)+seconds,long_term:strikes>5}))
const scHooks={url:'https://events.example.test/panel',enabled:false,secret_configured:false,pending_count:0,failed_count:0,events:[["login_success","Успешный вход"],["login_failed","Неудачный вход"],["config_create","Создание клиента"],["config_download","Скачивание конфига"],["node_create","Создание узла"],["node_update_apply","Обновление узла"],["node_offline","Узел недоступен"],["node_online","Узел в сети"],["backup_restore","Восстановление бэкапа"],["security_settings_update","Изменение безопасности"]].map(([key,label],i)=>({key,label,enabled:i<2}))}
const scAudit={enabled:false,mode:'http',format:'json',http_url:'https://audit.example.test/log',syslog_host:'logs.example.test',syslog_port:514,syslog_protocol:'udp',secret_configured:false}
const scCatalog=[
 ['secret_key','Ключ панели','После перезапуска потребуется повторный вход в панель.'],
 ['node_agent_api_key','Ключ агента','Обновите ключ на агентах, иначе панель потеряет связь с ними.'],
 ['telegram_bot_token','Токен Telegram','Проверьте подключение бота и доставку уведомлений после замены.']
].map(([secret_id,label,description],i)=>({secret_id,label,description,relay_date:['12.12.2026','08.11.2026',null][i],storage:i===2?'db':'env',env_key:i===2?null:secret_id.toUpperCase(),configured:true,masked_current:'•••• · демо',auto_generate:i!==2,requires_restart:i!==2,requires_relogin:i===0}))
function scMatches(entry){
 const [addr,len='32']=entry.split('/')
 const ipNumber=ip=>ip.split('.').reduce((n,x)=>n*256+Number(x),0)
 if(!/^\d{1,3}(\.\d{1,3}){3}$/.test(addr)||+len<0||+len>32)return false
 return Math.floor(ipNumber(scIP)/2**(32-len))===Math.floor(ipNumber(addr)/2**(32-len))
}
function securityPreview(p,m,b,value){
 const cfg=value('/security')
 cfg.relay_notes??={'192.0.2.1':'Основной компьютер','198.51.100.0/28':'Офис'}
 cfg.temp_whitelist=cfg.temp_whitelist.filter(x=>Date.parse(x.expires_at)>Date.now())
 const allowed=()=>!cfg.ip_restriction_enabled||!cfg.allowed_ips.length||cfg.allowed_ips.some(scMatches)||cfg.temp_whitelist.some(t=>t.ip===scIP)
 if(p==='/security/check-ip')return {client_ip:scIP,allowed:allowed()}
 if(p==='/security'&&m==='PATCH'){
  const entries=b.allowed_ips??cfg.allowed_ips,enabled=b.ip_restriction_enabled??cfg.ip_restriction_enabled
  if(enabled&&!entries.length)return fault('Добавьте адрес или подсеть.')
  if(enabled&&!b.confirm_own_lockout&&(b.allowed_ips||b.ip_restriction_enabled)&&!entries.some(scMatches)&&!cfg.temp_whitelist.some(t=>t.ip===scIP))return fault({code:'own_ip_not_allowed',client_ip:scIP,message:'Вашего адреса нет в списке'},409)
  const {confirm_own_lockout,...changes}=b
  Object.assign(cfg,changes)
  cfg.whitelist_firewall_active=!!(enabled&&cfg.whitelist_firewall)
  return cfg
 }
 if(p==='/security/temp-whitelist'&&m==='POST'){
  const ip=(b.ip||'').trim()
  if(!cfg.ip_restriction_enabled)return fault('Сначала включите ограничение по IP.')
  if(![1,12,24].includes(b.hours)||!/^\d{1,3}(\.\d{1,3}){3}$/.test(ip)||ip.split('.').some(x=>Number(x)>255))return fault('Для демо введите IPv4.')
  cfg.temp_whitelist=[...cfg.temp_whitelist.filter(t=>t.ip!==ip),{ip,hours:b.hours,expires_at:new Date(Date.now()+3600000*b.hours).toISOString()}]
  return cfg
 }
 if(p.startsWith('/security/temp-whitelist/')&&m==='DELETE'){
  cfg.temp_whitelist=cfg.temp_whitelist.filter(t=>t.ip!==decodeURIComponent(p.split('/').pop()))
  return cfg
 }
 if(p==='/security/scanner-bans')return {active_bans:scBans.map(x=>({...x,remaining_seconds:x.ban_until-Math.floor(Date.now()/1000)})).filter(x=>x.remaining_seconds>0)}
 if(p==='/security/scanner-bans/unban'){
  const i=scBans.findIndex(x=>x.ip===b.ip)
  if(i>=0)scBans.splice(i,1)
  return ok
 }
 if(p==='/security/scanner-bans/clear'){scBans.length=0;return {...ok,message:'Блокировки сняты в демо'}}
 if(p==='/security/event-webhooks'){
  if(m!=='GET'){
   if(b.enabled&&!/^https?:\/\//.test(b.url))return fault('Укажите URL для событий.')
   scHooks.enabled=b.enabled;scHooks.url=b.url||''
   scHooks.events.forEach(x=>{x.enabled=b.events?.find(e=>e.key===x.key)?.enabled??x.enabled})
   if(b.relay_secret_set)scHooks.secret_configured=true
  }
  return scHooks
 }
 if(p==='/security/audit-stream'){
  if(m!=='GET'){
   if(b.enabled&&b.mode!=='syslog'&&!/^https?:\/\//.test(b.http_url))return fault('Укажите URL получателя.')
   if(b.enabled&&b.mode!=='http'&&!b.syslog_host)return fault('Укажите хост Syslog.')
   for(const k of Object.keys(scAudit))if(Object.hasOwn(b,k))scAudit[k]=b[k]
   if(b.relay_secret_set)scAudit.secret_configured=true
  }
  return scAudit
 }
 if(p==='/security/audit-stream/test')return {results:{demo:'Локальный пример, без отправки'}}
 if(p==='/security/secrets-rotation')return scCatalog
 if(p.startsWith('/security/secrets-rotation/')){
  const item=scCatalog.find(x=>x.secret_id===b.secret_id)
  if(!item)return fault('Выберите запись из списка.')
  if(p.endsWith('/preview'))return {...item,masked_new_value:'•••• · пример',new_value:'DEMO',preview_token:'DEMO',confirm_phrase:'ROTATE',warnings:['Демонстрация. Службы и реальные ключи не изменятся.'],env_change:item.env_key?{path:'Демо',key:item.env_key,masked_new_value:'•••• · пример'}:null}
  if(b.confirm!=='ROTATE')return fault('Подтвердите действие.')
  item.relay_date=new Date().toLocaleDateString('ru-RU');item.masked_current='•••• · обновлено в демо'
  return {message:'Демонстрация завершена',next_steps:['В демо перезапуск не требуется.']}
 }
}
