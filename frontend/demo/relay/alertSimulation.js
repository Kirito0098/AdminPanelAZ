// Session-only notification simulator. No delivery calls or background jobs.
export const levels={critical:'Критический',warning:'Предупреждение',info:'Информация',recovery:'Восстановление'}
export const statuses={ok:'Доставлено',error:'Ошибка',skip:'Подавлено'}
export const channels={panel:'Панель',tg:'Telegram'}
export const templates=[
 ['node_offline_seconds','Узел недоступен','gte',180,'с','critical'],
 ['cpu_sustained','Высокая нагрузка CPU','gt',90,'% за 5 мин','warning'],
 ['disk_free','Мало места на диске','lt',10,'%','warning'],
 ['ha_error','Ошибка синхронизации HA','gte',1,'ошибок','critical'],
 ['cert_days','Истекает сертификат','lte',14,'дн.','warning'],
 ['proxy_offline','Прокси недоступен','gte',1,'прокси','critical'],
 ['connections_drop','Спад подключений','gt',50,'%','warning'],
 ['traffic_collector_lag_seconds','Остановлен сбор трафика','gt',300,'с','warning'],
 ['backup_age','Нет свежей резервной копии','gt',24,'ч','warning']
]
export function ruleUnit(rule){
 if(rule.event==='high_cpu'||rule.event==='high_ram')return '%'
 if(rule.metric?.endsWith('_seconds'))return 'с'
 return ({cpu_sustained:'%',disk_free:'%',connections_drop:'%',cert_days:'дн.',backup_age:'ч'})[rule.metric]||''
}
export const ruleMax=rule=>ruleUnit(rule)==='%'?100:1e9
export const signs={gt:'>',gte:'≥',lt:'<',lte:'≤',eq:'='}
export const severity=k=>templates.find(x=>x[0]===k)?.[5]||'warning'
export const sim={
 offset:0,origin:Date.now(),log:[],work:[],pending:[],clock:'Europe/Moscow',quiet:false,days:'all',from:'22:00',to:'08:00',urgent:true,digest:true,
 group:true,merge:true,limit:30,recovery:true,escalate:true,repeat:15,all:30,
 routes:Object.fromEntries(Object.keys(levels).map(k=>[k,{panel:true,tg:k!=='info',who:'all'}]))
}
export const now=()=>sim.origin+sim.offset
export function time(t){
 return new Date(t).toLocaleString('ru-RU',{timeZone:sim.clock,day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
}
function quiet(t){
 const local=new Date(new Date(t).toLocaleString('en-US',{timeZone:sim.clock}))
 const hm=String(local.getHours()).padStart(2,'0')+':'+String(local.getMinutes()).padStart(2,'0')
 if(!sim.quiet||!(sim.from<sim.to?hm>=sim.from&&hm<sim.to:hm>=sim.from||hm<sim.to))return false
 if(sim.from>sim.to&&hm<sim.to)local.setDate(local.getDate()-1)
 return sim.days==='all'||(sim.days==='weekend')===[0,6].includes(local.getDay())
}
let serial=0
let eventId=0
function log(event,channel,who,status,reason,at){
 sim.log.unshift({...event,deliveryGroup:event.deliveryGroup??++eventId,id:++serial,channel,who,status,reason,at})
}
const sample=(name,level,node)=>({name,level,node,category:'nodes',event:'alert_rule',enabled:true,matched:true})
for(let i=0;i<8;i++)log(sample('Нагрузка CPU · '+(91+i)+'%','warning','Амстердам'),i%2?'panel':'tg','admin','ok','Пример события за сутки',now()-(i+2)*3600000)
log(sample('Франкфурт снова в сети','recovery','Франкфурт'),'panel','admin','ok','Связь восстановлена',now()-4200000)
log(sample('Повторное предупреждение','warning','Франкфурт'),'panel','admin','skip','В пределах паузы между повторами',now()-1800000)
log(sample('Узел недоступен','critical','Хельсинки'),'tg','admin','error','Истекло время ожидания Telegram',now()-480000)

export function assess(e,ctx,at=now()){
 const route=sim.routes[e.level],who=e.broadcast?'all':route.who
 const active=sim.work.find(w=>w.node===e.node&&w.start<=at&&w.end>at)
 const common=!e.enabled?'Правило выключено':!e.matched?'Условие не выполнено':active?'Технические работы · '+active.reason:
 e.level==='recovery'&&!sim.recovery?'Сигналы восстановления отключены':
 !e.digest&&quiet(at)&&!(e.level==='critical'&&sim.urgent)?'Тихие часы':''
 return Object.keys(channels).map(channel=>{
  const names=(channel==='panel'?ctx.admins.filter(a=>a.categories[e.category]).map(a=>a.username):ctx.tg?.demoRecipients||[]).filter(n=>who==='all'||n===who)
  const recent=sim.log.filter(l=>l.at<=at&&at-l.at<3600000&&l.status==='ok'&&l.channel===channel)
  const previous=sim.log.find(l=>l.status==='ok'&&l.channel===channel&&l.node===e.node&&l.name===e.name&&l.at<=at)
  const tg=ctx.tg
  const reason=common||(!route[channel]?'Канал выключен для уровня':
   channel==='tg'&&(!tg?.bot_token_set||!tg.notify_enabled)?'Проверьте бота и уведомления Telegram':
   channel==='tg'&&!tg.events.some(x=>x.key===e.event&&x.enabled)?'Событие выключено в Telegram':
   !names.length?'Нет подписанных получателей':
   !e.step&&previous&&at-previous.at<(e.pause||0)*60000?'Пауза между повторами':
   !e.step&&sim.merge&&previous&&at-previous.at<300000?'Повтор объединён за 5 минут':
   !e.step&&sim.group&&e.node&&e.level!=='recovery'&&recent.some(l=>l.node===e.node&&l.level==='critical'&&at-l.at<300000)?'Включено в общий сигнал об отказе узла':
   recent.length>=sim.limit?'Достигнут лимит за час':'')
  return {channel,who:names.join(', ')||'—',reason,active:route[channel]}
 })
}
export function deliver(event,ctx,at=now(),only=''){
 event={...event,deliveryGroup:++eventId}
 const results=assess(event,ctx,at).filter(r=>only?r.channel===only:r.active)
 if(!results.length)results.push({channel:'panel',who:'—',reason:'Оба канала отключены'})
 for(const r of results)log(event,r.channel,r.who,r.reason?'skip':'ok',r.reason||'Проверка пройдена в демо',at)
 if(!only&&!event.step&&!sim.pending.some(j=>j.event.node===event.node&&j.event.name===event.name)&&event.level==='critical'&&sim.escalate&&results.some(x=>!x.reason)){
  sim.pending.push({event,repeat:at+sim.repeat*60000,all:at+sim.all*60000})
 }
}
export function advance(minutes,ctx){
 const start=now()
 sim.offset+=minutes*60000
 // Replay demo milestones in chronological order, including quiet-hours boundaries.
 for(let t=minutes?start+60000:start;t<=now();t+=60000){
  for(const w of sim.work.filter(w=>!w.report&&w.end<=t)){
   w.report=true
   w.count=new Set(sim.log.filter(l=>l.node===w.node&&l.at>=w.start&&l.at<=w.end&&l.reason.startsWith('Технические')).map(l=>l.deliveryGroup)).size
   deliver(sample('Работы завершены · проверка пройдена · подавлено '+w.count,'recovery',w.node),ctx,t)
  }
  for(const job of sim.pending){
   if(job.repeat<=t&&!job.sent){job.sent=true;deliver({...job.event,step:true,name:'Повтор · '+job.event.name},ctx,t)}
   if(job.all<=t)deliver({...job.event,step:true,broadcast:true,name:'Все администраторы · '+job.event.name},ctx,t)
  }
  sim.pending=sim.pending.filter(j=>j.all>t)
  if(minutes&&sim.digest&&quiet(t-60000)&&!quiet(t)){
   const missed=sim.log.filter(l=>!l.reported&&l.at<=t&&l.reason==='Тихие часы')
   if(missed.length){
    missed.forEach(l=>l.reported=true)
    deliver({...sample('Утренняя сводка · пропущено доставок '+missed.length,'info',''),digest:true,category:'tasks'},ctx,t)
   }
  }
 }
}
