// Demo telemetry is a fixed snapshot. Select example configs once so edits
// never transfer a simulated incident to another subscriber.
const sampleClients=nodes.map((n,i)=>listFor(n).find(x=>
 baseOnline(x)&&x.vpn_type==='openvpn'&&(i!==1||x.used>=30*GiB)))
const reviewedSignals=new Set()
const minute=60000
function sampleActivity(x){
 const slot=window.watchMode==='signals'?sampleClients.indexOf(x):-1
 const ip='198.51.100.'+(x.id%250+1)
 const recent=slot===0?[14,12,10,7,4,1]:[]
 const sessions=recent.map(age=>({ip,cause:'reset',start:+now-age*minute,end:+now-age*minute+40000}))
 const ips=slot===2?[ip,'203.0.113.72','192.0.2.18']:[ip]
 const start=recent.length?+now-20000:+now-((x.id*719)%25200+60)*1000
 ips.forEach((ip,i)=>sessions.push({ip,start:start+i*30000,end:null}))
 // Redistribute the daily total without changing the quota balance.
 const daily=Math.round(x.used/30)
 const last=slot===1?Math.floor(daily*.6):Math.floor(daily/24)
 const hours=Array.from({length:23},(_,i)=>Math.floor((daily-last)*(i+1)/23)-Math.floor((daily-last)*i/23))
 return {sessions,hours:[...hours,last]}
}
function detectSignals({sessions,hours},at){
 const hits=[]
 const drops=sessions.filter(s=>s.cause==='reset'&&s.end!=null&&s.end>at-15*minute&&s.end<=at)
 if(drops.length>=5)hits.push({kind:'drops',title:'Частые обрывы',
  detail:drops.length+' обрывов за 15 минут · порог 5',
  hint:'Сверьте время обрывов с событиями OpenVPN и уточните, менялась ли сеть клиента.'})
 const recent=hours.slice(-8)
 const typical=recent.slice(0,-1).sort((a,b)=>a-b)[3],last=recent.at(-1)
 if(recent.length===8&&typical>0&&last>=GiB/2&&last>=5*typical)
  hits.push({kind:'volume',title:'Скачок трафика',
   detail:human(last)+' за час · в '+(last/typical).toFixed(1).replace('.',',')+' раза выше медианы',
   hint:'Порог — от 512 МиБ и минимум в 5 раз выше медианы. Медиана за 7 предыдущих часов — '+human(typical)+' за час. Проверьте, не запускал ли абонент резервное копирование или загрузку.'})
 const ips=[...new Set(sessions.filter(s=>s.start<=at&&(s.end==null||s.end>at)).map(s=>s.ip))]
 if(ips.length>=3)hits.push({kind:'ips',title:'Несколько IP одновременно',
  detail:ips.length+' активных IP у одной конфигурации · порог 3',ips,
  hint:'Уточните, использует ли абонент несколько устройств. Совпадение само по себе не доказывает передачу доступа.'})
 return hits
}
function clientSignals(x){
 if(window.watchMode!=='signals'||!watchConnected(x))return []
 const n=nodes.find(n=>n.id===x.node_id)
 return detectSignals(sampleActivity(x),+now).map(hit=>{
  const id=[x.node_id,x.id,hit.kind].join('/')
  return {...hit,id,x,n,key:x.client_name+' · '+serviceTitle[x.vpn_type],reviewed:reviewedSignals.has(id)}
 })
}
function activitySessions(x){
 const {sessions}=sampleActivity(x)
 const recent_sessions=sessions.map(({ip,start,end},i)=>{
  const total=Math.floor(x.used*(i+1)/sessions.length)-Math.floor(x.used*i/sessions.length)
  return {profile:x.vpn_type,real_address:ip,virtual_address:x.local_ip,connected_since_at:new Date(start).toISOString(),
   duration_seconds:Math.floor(((end??+now)-start)/1000),is_active:end==null,bytes_received:Math.floor(total/4),bytes_sent:total-Math.floor(total/4)}
 }).reverse()
 const by_source=[...new Set(sessions.map(s=>s.ip))].map(client_ip=>{
  const rows=recent_sessions.filter(s=>s.real_address===client_ip)
  return {client_ip,sessions_count:rows.length,virtual_addresses:[x.local_ip],total_bytes:sum(rows,r=>r.bytes_received+r.bytes_sent),last_seen_at:now.toISOString()}
 })
 return {total_sessions:sessions.length,unique_sources:by_source.length,sources_total:by_source.length,unique_virtual_addresses:1,by_source,recent_sessions}
}
