// Per-node, in-memory examples. Never retain submitted credentials or connection links.
function warpDesk(p,m,b,q,value){
 const [,area,key,sub,arg]=p.split('/')
 if(node.node_kind==='proxy')return fault('Выберите VPN-узел',409)
 const w=value('/warper/relay-node'),main=node.id===1
 const meta={node_id:node.id,node_name:node.name,node_host:node.host}
 const catalog=['github','youtube','discord','spotify','openai','notion','figma','slack','dropbox','twitch','reddit','linkedin']
 const sample=name=>[name+'.example.test','cdn.'+name+'.example.test','api.'+name+'.example.test']
 if(!w.initialized)Object.assign(w,{initialized:true,installed:node.id!==2,active:main,version:'1.0',installedLists:main?['github','notion']:[],
  log:main?['Запущена служба sing-box','Обновлены списки доменов','Проверены правила DNS'].map((l,i)=>date(-(i+1)/96)+' · '+l):[],
  resolve:main,routes:main?['192.0.2.18','198.51.100.40']:[],ranges:main?'192.0.2.0/28\n198.51.100.0/26':'',route:'antizapret',
  mode:{mode:'warp',outbound_mode:'warp',fullvpn:false,autopatch:main,subnet:'198.18.0.0/15',mtu:1380,log_level:'info',warp_keys_source:'system'},
  service:{active:main,enabled:main,version:'1.12.0'},domains:{user_text:main?'# Рабочие сервисы\ndocs.example.test\nmedia.example.test':'',lists:{gemini:false,chatgpt:main}}})
 if(key!=='health'&&!w.installed)return fault('AZ-WARP не установлен на этом узле',409)
 const lines=text=>text.split(/\r?\n/).map(x=>x.split('#')[0].trim()).filter(Boolean)
 const ok=message=>{w.log.unshift(clock()+' · '+message);return {...meta,success:true,message}}
 if(key==='toggle'&&m==='POST'){
  w.active=b.enable??!w.active;w.service.active=w.active;w.mode.autopatch=w.active
  return ok(node.name+' · AZ-WARP '+(w.active?'включён':'выключен'))
 }
 if(['health','status'].includes(key))return {...meta,active:w.active,installed:w.installed,version:w.installed?w.version:null,conflict_antizapret_warp:false,missing_components:[],dns_patch_orphaned:!w.active&&w.mode.autopatch,status:{...w.mode,active:w.active,installed:w.installed,singbox:{...w.service,log_level:w.mode.log_level},kresd:{patched:w.mode.autopatch}}}
 if(key==='domains'){
  if(!sub)return {...meta,...w.domains,domains:lines(w.domains.user_text).map(domain=>({domain,name:domain}))}
  if(sub==='text'){
   if(lines(b.text).some(x=>!/^(\*\.)?([\w-]+\.)+[\w-]+$/i.test(x)))return fault('Проверьте домены. Введите по одному имени на строке без адреса страницы.')
   w.domains.user_text=b.text
  }
  if(sub==='lists')w.domains.lists[arg]=b.enable
  return ok('Списки доменов обновлены')
 }
 if(key==='catalog'){
  const name=arg?decodeURIComponent(arg):b?.name
  if(sub==='search')return {...meta,items:catalog.filter(n=>n.includes((q.get('query')||'').toLowerCase())).map((name,i)=>({name,popular:i<4,installed:w.installedLists.includes(name)}))}
  if(sub==='installed')return {...meta,items:w.installedLists.map(name=>({name,domains_count:sample(name).length,added_at:date(-5),updated_at:w.updated||date(-1)}))}
  if(sub==='show')return {...meta,name,count:sample(name).length,domains:sample(name)}
  if(sub==='add'&&catalog.includes(name)&&!w.installedLists.includes(name))w.installedLists.push(name)
  if(sub==='remove')w.installedLists=w.installedLists.filter(x=>x!==name)
  if(sub==='update')w.updated=clock()
  return ok('Каталог обновлён')
 }
 if(key==='ip-ranges'){
  if(m==='GET')return {...meta,content:w.ranges,ranges:lines(w.ranges)}
  if(sub==='mode')w.route=b.mode
  if(sub==='export'){w.exported=b.enable;return ok(b.enable?'Экспорт в AntiZapret включён':'Экспорт в AntiZapret выключен')}
  if(sub==='text'){
   if(lines(b.text).some(x=>!/^\d{1,3}(\.\d{1,3}){3}(\/(\d|[12]\d|3[0-2]))?$/.test(x)||x.split('/')[0].split('.').some(v=>+v>255)))return fault('Проверьте адрес IPv4 и длину префикса')
   w.ranges=b.text
  }
  return ok('Настройки подсетей сохранены')
 }
 if(key==='subnets')return {...meta,subnets:{route_mode:w.route,export:w.exported?'Включён':'Выключен',openvpn:'10.1.0.0/24',wireguard:'10.2.0.0/24',fake:w.mode.subnet}}
 if(key==='resolve'){
  if(m==='GET')return {...meta,enabled:w.resolve}
  if(!sub)w.resolve=b.enable
  if(sub==='sync')w.routes=lines(w.domains.user_text).map((_,i)=>'192.0.2.'+(10+i%240))
  if(sub==='clean')w.routes=b.domain?w.routes.filter((_,i)=>lines(w.domains.user_text)[i]!==b.domain):[]
  return ok('Данные DNS обновлены')
 }
 if(key==='ip-routes'){if(!sub)return {...meta,routes:w.routes};w.routes=[];return ok('Маршруты очищены')}
 if(key==='traffic'){
  const period=q.get('period')||'today',factor=({today:1,week:6,month:24,all:75})[period]||1
  const size=({today:12,week:7,month:15,all:10})[period]||12
  const chart=Array.from({length:size},(_,i)=>({ts:date((i-size+1)*(period==='today'?1/24:period==='week'?1:period==='month'?2:7)),rx:main?Math.round(factor*3500000000*(.26+Math.sin(i*1.35)**2)/size):0,tx:main?Math.round(factor*720000000*(.21+Math.cos(i*.83)**2)/size):0}))
  const sum=k=>chart.reduce((s,x)=>s+x[k],0)
  return {...meta,period,data:{chart,period_rx:sum('rx'),period_tx:sum('tx'),uptime:w.active?'2 д 4 ч':'—'}}
 }
 if(key==='logs')return {...meta,lines:w.log.slice(0,Number(q.get('lines')||200))}
 if(key==='doctor')return {...meta,passed:w.active,items:[{check:'Модуль AZ-WARP',status:'ok',text:'AZ-WARP · версия '+w.version},{check:'sing-box',status:w.active?'ok':'warn',text:w.active?'sing-box работает':'sing-box остановлен'},{check:'DNS',status:'info',text:w.mode.autopatch?'Автопатч включён':'Автопатч выключен'},{check:'Домены',status:'ok',text:'Синтаксис проверен'}]}
 if(key==='settings'){
  if(sub==='options')return {...meta,warp_keys:['system'],warp_key_items:[{source:'system',path:'warp.conf',address:'192.0.2.5',is_current:true}],wg_configs:['office.conf','reserve.conf'],ovpn_configs:[{path:'demo.ovpn',server:'vpn.example.test',needs_auth:false,saved_user:''}]}
  if(m==='GET')return {...meta,mode:w.mode}
  if(sub==='mode'){w.mode.mode=w.mode.outbound_mode=arg;if(arg==='warp')w.mode.warp_keys_source=b.key_source||'auto'}
  if(sub==='mtu')w.mode.mtu=b.mtu
  if(sub==='log-level')w.mode.log_level=b.level
  if(sub==='subnet')w.mode.subnet=b.subnet
  if(['autopatch','fullvpn'].includes(sub))w.mode[sub]=b.enable
  return ok('Настройки сохранены для узла «'+node.name+'»')
 }
 if(key==='singbox'){
  if(sub==='status')return {...meta,...w.service,mtu:w.mode.mtu,log_level:w.mode.log_level,state:w.active?'active':'inactive'}
  if(['start','stop','restart'].includes(sub))w.active=w.service.active=sub!=='stop'
  if(['enable','disable'].includes(sub))w.service.enabled=sub==='enable'
  if(sub==='upgrade')w.service.version='1.12.1'
  return ok('Состояние sing-box обновлено')
 }
 if(key==='updates'){
  if(sub==='demo'){if(b.id!==node.id)return fault('Выбран другой узел',409);w.version='1.1';return ok('Демо · AZ-WARP обновлён')}
  return {...meta,current:w.version,remote:'1.1',update_available:w.version!=='1.1'}
 }
 if(key==='resync'||key==='kresd')return ok(key==='resync'?'Правила восстановлены':'DNS перезапущен')
 return fault('Действие отсутствует в демо',404)
}
