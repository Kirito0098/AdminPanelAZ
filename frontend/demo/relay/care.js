// Shared by the monitoring strip, diagnostics and the filtered action journal.
const serviceTitle={openvpn:'OpenVPN',wireguard:'WireGuard',amneziawg2:'AmneziaWG'}
const watchOffline=n=>window.watchMode==='fault'&&n.id===3
const watchStopped=(n,type)=>window.watchMode==='fault'&&n.id===1&&type==='wireguard'
const watchConnected=x=>window.watchMode!=='empty'&&!watchOffline({id:x.node_id})&&!watchStopped({id:x.node_id},x.vpn_type)&&baseOnline(x)
function watchIssues(){
 if(window.watchMode==='empty')return []
 if(window.watchMode==='signals')return all().flatMap(clientSignals)
 return nodes.filter(n=>n.node_kind!=='proxy').flatMap(n=>{
  const count=listFor(n).filter(baseOnline)
  const {cpu_percent:cpu,memory_percent:ram}=watchLoad(n)
  if(watchOffline(n))return [{n,key:'Агент',title:'Узел недоступен',detail:'Агент не отвечает. До сбоя было подключений — '+count.length+'. Проверьте связь с узлом.',tab:'services'}]
  if(watchStopped(n,'wireguard'))return [{n,key:'WireGuard',title:'WireGuard остановлен',detail:'Прервано подключений — '+count.filter(x=>x.vpn_type==='wireguard').length+'. Проверьте службу перед перезапуском.',tab:'services'}]
  return cpu>=90||ram>=90?[{n,key:'Нагрузка',title:'CPU '+cpu+'% · память '+ram+'%',detail:'Проверьте динамику нагрузки и трафик клиентов.',tab:'resources'}]:[]
 })
}
function watchJournal(){
 const events=watchIssues().map(({n,key,title,detail},index)=>({
  id:-1-index,username:'Мониторинг',actor_username:'Мониторинг',action:'Сигнал мониторинга',
  details:n.name+' · '+(title.startsWith(key)?title:key+' · '+title)+'. '+detail,created_at:now.toISOString(),timestamp:now.toISOString()
 }))
 return [...logs,...events]
}
// The demo has no transport field. Split each OpenVPN profile deterministically.
const bootTimes=new Map()
function vpnUptime(n){
 const start=bootTimes.get(n.id)
 if(!start)return '12 д. 4 ч.'
 const minutes=Math.floor((Date.now()-start)/60000)
 return minutes<1?'менее минуты':minutes+' мин'
}
window.care={
 rebooted:id=>bootTimes.set(id,Date.now()),
 vpn(id){
  const n=nodes.find(x=>x.id===id)
  if(!n)return null
  const group=demoGroups.find(g=>groupMembers(g).includes(id))
  const ha=group&&groupView(group)
  const known=n.status==='online'&&window.watchMode!=='empty'&&!watchOffline(n)
  const clients=known?listFor(n).filter(watchConnected):[]
  const counts=Array(6).fill(0)
  for(const x of clients){
   const side=x.id%2
   if(x.vpn_type==='openvpn')counts[side*2+Math.floor(x.id/2)%2]++
   if(x.vpn_type==='wireguard')counts[4+side]++
  }
  return {ha,known,...watchLoad(n),uptime:vpnUptime(n),total:known?clients.length:null,
   profiles:known?counts.reduce((sum,n)=>sum+n,0):null,
   units:counts.map((count,i)=>({count:known?count:null,up:known?!watchStopped(n,i<4?'openvpn':'wireguard'):null}))}
 },
 issues:watchIssues,
 review(id,value){
  if(value)reviewedSignals.add(id)
  else reviewedSignals.delete(id)
  window.dispatchEvent(new Event('relay-review'))
 },
 service:x=>serviceTitle[x.vpn_type],
 configs({owner,config,row}){
  if(owner!=null)return all().filter(x=>x.owner_id===owner)
  const name=row?.clientName??config?.client_name
  const type=row?.protocol??config?.vpn_type
  const id=row?.nodeId??config?.node_id??nodes.find(n=>n.name===row?.nodeName)?.id??node.id
  return all().filter(x=>x.node_id===Number(id)&&x.client_name===name&&x.vpn_type===type)
 },
 check(x){
  const u=users.find(u=>u.id===x.owner_id)
  const n=nodes.find(n=>n.id===x.node_id)
  const unknown=window.watchMode==='empty'||watchOffline(n)
  const stopped=watchStopped(n,x.vpn_type)
  const until=['access_until' in x?x.access_until:x.cert_expires_at,x.expires_at,u?.access_until].filter(Boolean).sort()[0]
  const expired=Date.parse(until)<Date.now()
  const denied=blocked(x)||u?.is_active===false
  const left=Math.min(x.limit?x.limit-x.used:Infinity,u?.traffic_limit_bytes?u.traffic_limit_bytes-sum(owned(u),c=>c.used):Infinity)
  const live=watchConnected(x)
  const reason=denied?'Доступ заблокирован':expired?'Срок доступа истёк':left<=0?'Лимит исчерпан':unknown?(watchOffline(n)?'Узел не отвечает':'Нет данных'):stopped?'Служба остановлена':live?'Подключение активно':'Нет активной сессии'
  const first=+now-((x.id*719)%25200+60)*1000
  const last=live||((stopped||watchOffline(n))&&baseOnline(x))?first:+now-86400000
  const signals=clientSignals(x)
  const history=signals.some(s=>s.kind==='drops'||s.kind==='ips')?
   sampleActivity(x).sessions.flatMap(s=>[
    {at:s.start,text:'Подключение · '+s.ip},
    ...(s.end?[{at:s.end,text:'Обрыв соединения'}]:[])
   ]).reverse():window.watchMode==='empty'||(!x.used&&!live)?[]:[
   ...(!live?[{at:+now,text:reason}]:[]),
   {at:last,text:'Подключение установлено'},
   {at:last-45000,text:'Предыдущая сессия завершена'}
  ]
  const errors=window.watchMode==='empty'||watchOffline(n)?'нет данных':stopped?(Date.now()-Number(now)<900000?'1 · служба остановлена':'0'):x.vpn_type!=='openvpn'?'нет данных':window.watchMode==='fault'?'журнал недоступен':
    vpnEvents(n).profiles.flatMap(p=>p.recent_lines).filter(line=>line.includes('  '+x.client_name+'/')&&line.includes('ERROR')&&Date.now()-Date.parse(line.split(' ')[0])<900000).length
  return {signals,reason,errors,live,service:serviceTitle[x.vpn_type],history,
   tone:denied||expired||left<=0||stopped||watchOffline(n)?'bad':live?'good':'muted',
   checks:[
    ['Узел',watchOffline(n)?'Недоступен':unknown?'Нет данных':'На связи'],
    [serviceTitle[x.vpn_type],unknown?'Нет данных':stopped?'Остановлена':'Работает'],
    ['Доступ',denied?'Заблокирован':until?'До '+new Date(until).toLocaleDateString('ru-RU'):'Без срока'],
    ['Остаток трафика',isFinite(left)?human(Math.max(left,0)):'Без лимита'],
    ['Последний IP',history.length?'198.51.100.'+(x.id%250+1):'—'],
    ['Сеть',history.length?watchCities[x.id%8]+' · '+watchProviders[x.id%7]:'—']
   ]}
 }
}
