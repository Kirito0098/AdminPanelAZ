 const watchCities=['Москва','Казань','Самара','Москва','Пермь','Санкт-Петербург','Санкт-Петербург','Екатеринбург']
 const watchProviders=['Спектр','Орион','Север','Спектр','Вектор','Горизонт','Орион']
// Monitoring snapshots are derived from the same configs as the Clients page.
window.watchMode='normal'
function watchLoad(n){
 if(window.watchMode==='stress')return {cpu_percent:96,memory_percent:92}
 const slot=n.id<=3?n.id:1+n.id%6
 return {cpu_percent:15+slot*8,memory_percent:38+slot*7}
}
function snapshot(q){
 const fleet=q.get('scope')==='all'
 const servers=fleet?nodes.filter(n=>n.node_kind!=='proxy'):[node]
 const fault=window.watchMode==='fault'
 const unavailable=watchOffline
 const ready=servers.filter(n=>!unavailable(n))
 const connected=watchConnected
 const summaries=servers.map(n=>{
  if(unavailable(n))return {node_id:n.id,node_name:n.name,status:'offline',error:'Нет ответа',server_ip:n.host,active_services:0,total_services:3,connected_openvpn:0,connected_wireguard:0,connected_amneziawg2:0}
  const rows=listFor(n).filter(connected)
  const count=protocol=>rows.filter(x=>x.vpn_type===protocol).length
  return {node_id:n.id,node_name:n.name,status:n.status,server_ip:n.host,
   connected_openvpn:count('openvpn'),connected_wireguard:count('wireguard'),connected_amneziawg2:count('amneziawg2'),
   active_services:fault&&n.id===1?2:3,total_services:3,...watchLoad(n),
   total_traffic_bytes:sum(listFor(n),x=>x.used),health_score:99-n.id,health_level:'ok',cidr_routes_count:1532}
 })
 const rows=ready.flatMap(n=>listFor(n).filter(connected))
 const unique=new Map()
 for(const x of rows){
  const key=[x.client_name,x.vpn_type].join('/')
  if(!unique.has(key)||x.node_id===node.id)unique.set(key,x)
 }
 const selected=fleet&&q.get('ha_mode')!=='raw'?[...unique.values()]:rows
 const cities=watchCities,providers=watchProviders
 const shown=new Set(selected.map(x=>x.client_name+'/'+x.vpn_type))
 const offline=window.watchMode==='empty'?[]:ready.flatMap(n=>listFor(n)).filter(x=>{
  const id=x.client_name+'/'+x.vpn_type
  if(x.vpn_type==='openvpn'||baseOnline(x))return false
  if(fleet&&q.get('ha_mode')!=='raw'&&shown.has(id))return false
  shown.add(id)
  return true
 })
 const elapsed=Math.floor((Date.now()-Number(now))/1000)
 const bytes=(x,initial)=>initial+x.id*412+elapsed*(1100+137*(x.id%47))
 const peers=selected.concat(offline).map(x=>({
  ...x,common_name:x.client_name,virtual_address:x.local_ip,real_address:'198.51.100.'+(x.id%250+1)+':4411',
  city:cities[x.id%8],location_label:cities[x.id%8],country:'Россия',isp:providers[x.id%7],
  profile:x.id%2?'vpn':'antizapret',client_id:String(x.id),endpoint:'198.51.100.'+(x.id%250+1)+':4411',
  connected_since_ts:Math.floor(+now/1000)-(window.watchMode==='signals'&&x===sampleClients[0]?20:(x.id*719)%25200+60),connected_since:x.created_at,bytes_received:bytes(x,3124131),bytes_sent:bytes(x,234256),
  transfer_tx:online(x)?bytes(x,3124131):0,transfer_rx:online(x)?bytes(x,456455):0,interface:'wg0',
  allowed_ips:x.local_ip+'/32',public_key:'demo'+x.id,online:online(x),is_online:online(x),latest_handshake:online(x)?clock():date(-1)
 }))
 const matches=type=>peers.filter(x=>x.vpn_type===type)
 const services=ready.flatMap(n=>['OpenVPN','WireGuard','AmneziaWG'].map(name=>({
  name,service:name,description:n.name,active:!(fault&&n.id===1&&name==='WireGuard'),status:fault&&n.id===1&&name==='WireGuard'?'failed':'active',enabled:true
 })))
 return {scope:fleet?'all':'node',nodes_total:servers.length,nodes_online:ready.length,
  nodes_summary:summaries,server_ip:fleet?null:node.host,node_id:node.id,node_name:node.name,
  services,openvpn_data_source:fleet?'federated':'management_socket',geoip_mode:'local_mmdb',
  openvpn_clients:matches('openvpn'),wireguard_peers:matches('wireguard'),amneziawg2_peers:matches('amneziawg2'),
  total_connected_openvpn:matches('openvpn').length,total_connected_wireguard:matches('wireguard').filter(x=>x.online).length,
  total_connected_amneziawg2:matches('amneziawg2').filter(x=>x.online).length,timestamp:clock()}
}

function actionCsv(){
 const field=value=>{
  let text=String(value??'')
  if(/^[\s]*[=+@-]/.test(text))text="'"+text
  return '"'+text.replaceAll('"','""')+'"'
 }
 const records=[['Время','Администратор','Действие','Детали'],...watchJournal().map(r=>[r.created_at,r.actor_username,r.action,r.details])]
 return new Response('\uFEFF'+records.map(r=>r.map(field).join(';')).join('\r\n'),{headers:{'Content-Type':'text/csv; charset=utf-8','Content-Disposition':'attachment; filename="relay-actions.csv"'}})
}
function vpnEvents(server=node){
 if(window.watchMode==='empty')return {profiles:[],timestamp:clock()}
 if(window.watchMode==='fault')return fault('Не удалось получить события OpenVPN в демо',503)
 const clients=listFor(server).filter(x=>x.vpn_type==="openvpn")
 const profiles=['vpn','antizapret'].map((profile,k)=>{
  const lines=Array.from({length:36},(_,i)=>{
   const client=clients[(i+k)%clients.length],user=client?.client_name||'demo'
   const stamp=new Date(+now-(36-i)*47000).toISOString()
   const event=['INFO Peer Connection Initiated','INFO PUSH_REPLY,route 10.1.0.0 255.255.0.0,dhcp-option DNS 10.1.0.1,redirect-gateway def1,topology subnet,ping 10,ping-restart 120','WARNING Inactivity timeout','INFO TLS handshake completed','INFO MULTI: primary virtual IP','ERROR TLS handshake failed'][i%6]
   return stamp+'  '+user+'/198.51.100.'+((client?.id||0)%250+1)+':4411  '+event
  })
  if(window.watchMode==='signals'&&k===0){
   const x=sampleClients[0]
   if(x&&x.node_id===server.id&&watchConnected(x)){
    for(const s of sampleActivity(x).sessions){
     const prefix='  '+x.client_name+'/'+s.ip+':4411  '
     lines.push(new Date(s.start).toISOString()+prefix+'INFO Peer Connection Initiated')
     if(s.end)lines.push(new Date(s.end).toISOString()+prefix+'ERROR Connection reset')
    }
    lines.sort()
   }
  }
  return {profile,source_name:'openvpn-'+profile+'.log',exists:true,updated_at_ts:Math.floor(+now/1000),line_count:lines.length,recent_lines:lines}
 })
 return {profiles,timestamp:clock()}
}
