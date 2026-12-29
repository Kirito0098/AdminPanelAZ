// Fleet operations stay in the standalone demo. The maintenance marker is administrative.
// Seed proxy agents after VPN fixtures, without generating VPN configs for them.
for(const [id,name,target] of [[4,'Москва',1],[5,'Санкт-Петербург',2]]){
 const vpn=nodes.find(n=>n.id===target)
 nodes.push({id,name,node_kind:'proxy',linked_vpn_node_id:target,destination_ip:vpn.host,
  host:'192.0.2.'+(70+id),port:9101,is_local:false,status:'online',transport:'mtls',
  mtls_enabled:true,metadata:{},created_at:date(-20),updated_at:clock(),last_seen_at:clock()})
 lists.push([])
}
const maintenance=new Set()
const fleetEvents=[]
function fleetUpdate(n){
 fleetRecord(n,n.demo_updated?'Агент уже актуален':'Агент обновлён в демо','ok','update')
 n.agent_version='1.18.5-demo'
 n.demo_updated=true
}
function fleetRecord(n,action,result='ok',kind='change',checks){
 const at=clock()
 // Preserve the observation without retaining live node objects.
 const report=checks?.map(({name,text,reason,result})=>({name,text,reason,result}))
 fleetEvents.unshift({name:n.name,action,at,result,kind,report})
 record(action,n.name)
}
window.fleet={
 events:fleetEvents,record:fleetRecord,ha:n=>activeHa(n),
 bytes:v=>v==null?"—":v>=1024*GiB?(v/GiB/1024).toLocaleString("ru-RU",{maximumFractionDigits:2})+" ТБ":(v/GiB).toLocaleString("ru-RU",{maximumFractionDigits:1})+" ГБ",
 stats(n){
  const server=nodes.find(x=>x.id===n.id)
  const configs=server?listFor(server):[]
  const offline=watchOffline(n)||n.status==='offline'
  const unknown=window.watchMode==='empty'||n.status==='unknown'
  const proxy=n.node_kind==='proxy'
  const load=watchLoad(n)
  const servicing=maintenance.has(n.id)
  const issue=watchIssues().find(i=>i.n.id===n.id&&!i.x)
  return {offline,unknown,proxy,servicing,issue:issue?.title,
   bytes:proxy||offline||unknown?null:sum(configs,x=>x.used),
   count:configs.length,live:offline||unknown||proxy?null:configs.filter(watchConnected).length,
   cpu:offline||unknown?null:Math.min(100,load.cpu_percent),ram:offline||unknown?null:Math.min(100,load.memory_percent),
   label:offline?'Нет связи':unknown?'Нет данных':issue?'Внимание':'В сети'}
 },
 mark(group,enabled){
  for(const n of group){
   if(maintenance.has(n.id)===enabled)continue
   if(enabled)maintenance.add(n.id)
   else maintenance.delete(n.id)
   fleetRecord(n,enabled?'Начато обслуживание':'Обслуживание завершено','ok','service')
  }
 }
}
