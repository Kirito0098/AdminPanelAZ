// Standalone fixtures only, keyed by VPN node. Manual Guard scans never execute actions.
const ovNodes=new Map()
const ovUnits=['antizapret-udp','antizapret-tcp','vpn-udp','vpn-tcp']
const ovThresholds={notify:40,kill:80,kill_restart:120,kill_restart_temp_ban:150}
function ovState(id){
 if(!ovNodes.has(id)){
  const event={id:1,node_id:id,created_at:date(-22/1440),unit:'vpn-udp',common_name:'office-router',real_address:'192.0.2.27',error_count:46,window_seconds:60,mode:'notify',actions:[],manual:false,result:'notified'}
  const ban=date(38/1440)
  const history=[
   ['banned','kill_restart_temp_ban',['kill','restart','temp_ban']],
   ['failed','kill_restart',['restart']],
   ['restarted','kill_restart',['kill','restart']],['killed','kill',['kill']]
  ].map(([result,mode,actions],i)=>({...event,id:3+i,created_at:date(-(82+i*75)/1440),common_name:['travel-phone','home-router','work-laptop','test-pc'][i],error_count:165-i*18,result,mode,actions,ban_expires_at:i===0?ban:null}))
  ovNodes.set(id,{
   saved:{mtu_openvpn:id===1?1360:1420,mtu_wireguard:1380,dco:'off'},
   installed:id===1?{mtu_openvpn:1400,mtu_wireguard:1400,dco:'off'}:null,
   multi:{enabled:id===1,on_disk:false,warnings:[]},
   tuning:{duplicate_cn:'off',logs:'on',duplicate_cn_desired:false,logs_desired:id!==1,in_sync:id!==1,restore_needed:id===1,
    mtu_openvpn:id===3?1360:1420,mtu_wireguard:1380,dco:id===2?'unknown':'off',patch:{custom_binary:false,in_use:false,algorithm:1},
    protocols:ovUnits.map((n,i)=>({unit:'openvpn-server@'+n,enabled:i!==1})),update_timer:true,confs:ovUnits.map(n=>n+'.conf'),warnings:[],restarted:[]},
   guard:{node_id:id,enabled:id===1,mode:'notify',threshold_count:40,window_seconds:60,escalate_after_seconds:30,cooldown_minutes:5,temp_ban_minutes:15,watch_units:['antizapret-udp','vpn-udp'],recommended_threshold:40,recommended_by_mode:ovThresholds},
   events:id===1?[event,...history,{...event,id:2,created_at:date(-1),unit:'antizapret-udp',error_count:12,manual:true,actions:[],result:'ok'}]:[]
  })
 }
 return ovNodes.get(id)
}
function ovDemo(p,m,b,q){
 const multi=p.match(/^\/nodes\/(\d+)\/openvpn-multihome$/)
 const guard=p.startsWith('/openvpn-buffer-guard/')
 if(!multi&&!guard&&!p.startsWith('/openvpn-tuning'))return
 const id=multi?+multi[1]:guard?Number(b?.node_id||q.get('node_id')||node.id):node.id
 const n=nodes.find(x=>x.id===id)
 if(!n||n.node_kind==='proxy')return fault('Выберите VPN-узел')
 const state=ovState(id),t=state.tuning
 const part=p.split('/')[2]
 const group=demoGroups.find(g=>g.primary_node_id===id&&g.sync_mode==='auto')
 const keys=['mtu_openvpn','mtu_wireguard','dco']
 const review=()=>({...t,review:{saved:state.saved,installed:state.installed,
  peers:(group?.replica_node_ids||[]).map(r=>({name:nodes.find(x=>x.id===r)?.name||'Узел '+r,...ovState(r).tuning})),
  compatibility:id===1?{version:'2.6.12',driver:true,legacy:['office-router']}:null}})
 if(guard&&part==='demo'&&m==='POST'){
  state.once=b.once
  return {ok:true}
 }
 if(guard&&state.once===part){
  state.once=null
  if(part==='settings')return fault('Узел «'+n.name+'» не отвечает',503)
  if(part==='events')return fault('Не удалось загрузить события',503)
 }
 if(m==='GET')return multi?state.multi:guard?part==='events'?state.events.slice(0,20):state.guard:review()
 if(id!==node.id&&!(guard&&demoGroups.some(g=>g.primary_node_id===node.id&&g.replica_node_ids.includes(id))))return fault('Активный узел изменился',409)
 if(guard){
  const g=state.guard
  if(part==='scan'){
   const unread=state.once==='journal'
   state.once=null
   const result=g.watch_units.map((unit,i)=>{
    if(unread&&i===0){
     const failed={id:++counter,node_id:id,created_at:clock(),unit,error_count:0,window_seconds:g.window_seconds,mode:g.mode,actions:[],manual:true,result:'failed',detail:JSON.stringify({sample_ok:false,error:'Нет доступа к журналу службы'})}
     state.events.unshift(failed)
     return {...failed,total:0,threshold:g.threshold_count,threshold_exceeded:false}
    }
    const total=i===0?48:9,hit=total>=g.threshold_count
    const event={id:++counter,node_id:id,created_at:clock(),unit,error_count:total,window_seconds:g.window_seconds,mode:g.mode,actions:[],manual:true,result:hit?'threshold':'ok',common_name:hit?'office-router':null,real_address:hit?'192.0.2.27':null}
    state.events.unshift(event)
    return {...event,total,threshold:g.threshold_count,threshold_exceeded:hit,top_cn:event.common_name}
   })
   return result
  }
  if(!Object.hasOwn(ovThresholds,b.mode)||!Array.isArray(b.watch_units)||!b.watch_units.length||b.watch_units.some(x=>!ovUnits.includes(x)))return fault('Проверьте режим и выберите службы')
  for(const [k,min,max] of [['threshold_count',10,1000000],['window_seconds',10,600],['escalate_after_seconds',5,300],['cooldown_minutes',1,1440],['temp_ban_minutes',5,10080]])
   if(!Number.isInteger(b[k])||b[k]<min||b[k]>max)return fault('Значение вне допустимого диапазона')
  return Object.assign(g,b,{recommended_by_mode:ovThresholds,recommended_threshold:ovThresholds[b.mode],updated_at:clock()})
 }
 if(activeHa(n)?.role==='replica')return fault('Настройки меняются на основном узле',409)
 if(multi)return Object.assign(state.multi,{enabled:!!b.enabled,on_disk:!!b.enabled})
 let changes={}
 if(!part)changes={duplicate_cn:b.duplicate?'on':'off',logs:b.logs?'on':'off',duplicate_cn_desired:b.duplicate,logs_desired:b.logs,in_sync:true,restore_needed:false}
 else if(part==='snapshot'){
  if(b.node!==id||!['saved','installed','align'].includes(b.source))return fault('Выбор узла или снимка изменился',409)
  const target=b.source==='align'&&group?t:state[b.source]
  if(!target||!['on','off'].includes(target.dco))return fault('Нет полного снимка',409)
  for(const key of keys)changes[key]=target[key]
 }
 else if(part==='mtu'){
  for(const k of ['openvpn','wireguard'])if(b[k]!=null){
   if(!Number.isInteger(b[k])||b[k]<1280||b[k]>1420)return fault('MTU от 1280 до 1420')
   changes['mtu_'+k]=b[k]
  }
  if(!Object.keys(changes).length)return fault('Укажите MTU')
 }else if(part==='dco'){
  changes.dco=b.enabled?'on':'off'
 }else if(part==='protocols'){
  const units=Object.keys(b.units||{})
  if(!units.length||units.some(k=>!t.protocols.some(u=>u.unit===k)||typeof b.units[k]!=='boolean'))return fault('Проверьте службы')
  changes.protocols=t.protocols.map(x=>({...x,enabled:b.units[x.unit]??x.enabled}))
  changes.applied=changes.protocols.filter(x=>units.includes(x.unit)).map(x=>({...x,ok:true}))
 }else if(part==='patch'){
  if(![1,2,3,4].includes(b.algorithm))return fault('Выберите вариант сборки')
  const custom=b.algorithm!==1
  changes.patch={in_use:custom,custom_binary:custom,algorithm:b.algorithm,unit_exec:custom?'/usr/local/sbin/openvpn':'/usr/sbin/openvpn'}
  changes.patch_output=custom?'Демо · выбранная сборка активна':'Демо · используется штатная сборка'
 }else return fault('Неизвестный параметр')
 Object.assign(t,changes)
 if(part!=='snapshot'||b.source!=='align')for(const key of keys)if(key in changes)state.saved[key]=changes[key]
 if(group)for(const replica of group.replica_node_ids){
  const peer=ovState(replica)
  Object.assign(peer.tuning,structuredClone(changes))
  for(const key of keys)if(key in changes)peer.saved[key]=changes[key]
 }
 return review()
}
