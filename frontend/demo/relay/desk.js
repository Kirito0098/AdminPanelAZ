 // Demo-only data shared by the inbox and the subscriber profile.
const cases=new Map()
window.relayDesk={
 ticket(id){
  if(!cases.has(id))cases.set(id,{
   status:id<4?0:id%4,notes:[],sent:new Map(),attachment:null,quote:null
  })
  return cases.get(id)
 },
 info(id){
  const u=users.find(x=>x.id===id)
  if(!u)return null
  const devices=owned(u)
  return {
   name:u.username,until:u.access_until,
   used:human(sum(devices,x=>x.used)),limit:u.traffic_limit_bytes?human(u.traffic_limit_bytes):'∞',
   active:devices.filter(watchConnected).length,
   devices:devices.map(x=>({name:x.client_name,node:x.node_name,protocol:x.vpn_type,active:watchConnected(x)}))
  }
 },
 extend(id,days){
  const u=users.find(x=>x.id===id)
  if(u && u.access_until)userAction(u,'extend',{days})
 }
}
