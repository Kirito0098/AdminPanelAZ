// Synthetic panel responses only. No configuration files or host commands.
function awgDesk(p,m,b,value){
 const group=activeHa(node), local=value('/awg2/relay-state')
 const accounts=(listFor(node)||[]).filter(c=>c.vpn_type==='amneziawg2')
 const split=accounts.filter((_,i)=>i%2===0),full=accounts.filter((_,i)=>i%2)
 const pool=nodes.filter(n=>n.node_kind!=='proxy').map(n=>{
  const ha=activeHa(n),missing=watchOffline(n)||window.watchMode==='empty'
  return {id:n.id,name:n.name,role:ha?.role,group:ha?.group_name,state:missing?'Нет данных':!n.awg2_installed?'Нет AWG':ha?.syncError?'Ошибка HA':ha?.role==='replica'?(ha.sync_status==='synced'?'Синхронизирован':'Проверить HA'):ha?'Источник':'Вне HA'}
 })
 const names=split.slice(0,2).map(c=>c.client_name)
 const base={node_id:node.id,node_name:node.name,node_host:node.host,installed:node.awg2_installed,group,pool,affected:local.applied?[]:names,reissue:local.applied?names:[],online:[split.filter(watchConnected).length,full.filter(watchConnected).length],sessions:accounts.filter(watchConnected).slice(0,4).map(c=>c.client_name),temporary:accounts.slice(-2).map(c=>c.client_name),unknown:watchOffline(node)||window.watchMode==="empty"}
 if(p==='/awg2/health')return {...base,awg_client:true,overlay_dir:true,amnezia_dir:true,missing_components:[]}
 if(p==='/awg2/status')return {...base,services_env:{AZ_IFACE:'az0',VPN_IFACE:'vpn0',AZ_PORT:'51821',VPN_PORT:'51820',AZ_SUBNET:'10.31.0.0/24',VPN_SUBNET:'10.32.0.0/24'},client_counts:{antizapret:split.length,vpn:full.length}}
 if(p==='/awg2/obfuscation'&&m==='GET')return {...base,preset:'medium',template:'quic',fp:'chrome',host:'demo.example.test',mtu:1420,generated:date(-3),params:{Jc:'5',Jmin:'10',Jmax:'50'}}
 if(p==='/awg2/clients/routes/refresh'){
  const dry_run=b.dry_run!==false
  if(!dry_run&&group?.role==='replica')return fault('Выберите основной узел HA',409)
  const routes=['192.0.2.0/24','198.51.100.0/24']
  const clients=split.map(({client_name:name},i)=>{
   const changed=!local.applied&&i<2
   return {name,tunnel:'antizapret',changed,added:changed?routes.slice(i):[],removed:changed&&!i?['203.0.113.0/24']:[],exported:changed&&!dry_run}
  })
  const updated=clients.filter(c=>c.changed).length
  if(!dry_run&&updated)local.applied=true
  return {...base,dry_run,clients,routes,summary:{total:clients.length,updated,unchanged:clients.length-updated,failed:0,routes:routes.length},ha:{queued:!!group&&!dry_run&&updated>0,errors:[]}}
 }
 return fault('Операция недоступна. Настройки не изменены.',409)
}
