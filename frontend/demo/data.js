const now=new Date(),date=days=>new Date(+now+86400000*days).toISOString()
const nodes=['Амстердам','Франкфурт','Хельсинки'].map((name,i)=>({id:i+1,name,host:'203.0.113.'+(12+i),port:9100,status:'online',is_local:!i,transport:'https',agent_version:'1.18.4',metadata:{},created_at:date(-120),updated_at:date(0)}))
let node=nodes[0],counter=5000
const users=Array.from({length:145},(_,i)=>({id:i+1,role:i?'user':'admin',username:i?['alex','anna','denis','ivan','max','olga','irina','sergey'][i-1]||'user_'+(1000+i):'admin',is_active:true,theme:'dark',timezone:'Europe/Moscow',panel_login_enabled:true,must_change_password:false,created_at:date(-180+i),access_until:i?date(i%14===4?-2:i%70+1):null,config_quota:10,can_create_configs:true,can_manage_configs:true}))
const protocols=['openvpn','wireguard','amneziawg2']
const lists=nodes.map((node,k)=>Array.from({length:[84,61,46][k]},(_,i)=>{
let owner=users[1+(k*65+i)%144]
return {id:100*k+i+1,owner_id:owner.id,owner_username:owner.username,client_name:owner.username+'-'+['router','macbook','iphone','pixel','office','laptop','ipad'][i%7],vpn_type:protocols[Math.floor(i/6)%3],cert_expire_days:365,cert_days_left:i%8===1?15:180-i,cert_expires_at:date(i%8===1?15:180-i),created_at:date(-30-i),updated_at:date(-2),tags:[],node_id:node.id,node_name:node.name,node_label:node.name,on_active_node:true,profile_files:[]}}))
const threads=users.slice(1,7).map((u,i)=>({user_id:u.id,username:u.username,last_text:['Подскажите, как подключить второй телефон?','Хочу продлить доступ на месяц','Спасибо, всё работает!','Можно получить файл для роутера?','Подключение восстановилось','Когда закончится подписка?'][i],last_at:date(-i/24),last_direction:'in',last_message_id:i+1,unread_count:i<2?1:0}))
const chats=Object.fromEntries(threads.map(t=>[t.user_id,[{id:t.last_message_id,direction:'in',text:t.last_text,created_at:t.last_at,admin_id:null}]]))
const files={domains:'example.org\nexample.com',addresses:'198.51.100.0/24'}
let timer
function notice(msg){let el=document.getElementById('demoNotice')||document.createElement('div');el.id='demoNotice';el.textContent=msg;document.body.appendChild(el);clearTimeout(timer);timer=setTimeout(()=>el.remove(),3000)}
const schema=(method,p)=>defaults[method+' '+p]??defaults[method+' '+p.replace(/\/\d+(?=\/|$)/g,'/~')]
function api(p,m,b){
let c=lists[node.id-1],s=schema(m,p),id=Number(p.split('/')[2]),u=users.find(x=>x.id===id),x=c.find(x=>x.id===id)
if(p==='/auth/refresh'||p==='/auth/login')return {access_token:'demo',token_type:'bearer'}
if(p==='/auth/me')return users[0]
if(p==='/nodes')return nodes
if(p.endsWith('/activate')&&p.startsWith('/nodes/'))node=nodes[id-1]||node
if(p==='/nodes/active'||p.endsWith('/activate'))return {node,active:true}

if(p==='/awg2/health')return {installed:true,active:true}
if(p==='/awg2/status')return {installed:true,services_env:{VPN_IFACE:'vpn0',AZ_IFACE:'az0',VPN_PORT:'51820',AZ_PORT:'51821'},client_counts:{antizapret:8,vpn:16}}
if(p==='/warper/health')return {...s,installed:true,active:true,version:'1.0'}
if(p==='/warper/status')return {...s,status:{active:true,installed:true}}
if(p==='/routing/antizapret-settings'){
const fields=[['DNS','DNS-сервер','192.0.2.1'],['MTU','Размер пакета','1420'],['IPV6','Поддержка IPv6','1']]
return {settings:Object.fromEntries(fields.map(([k,t,v])=>[k,v])),schema:fields.map(([key,title],i)=>({key,title,html_id:key,env:key,type:['string','number','flag'][i],param_label:key,description:title}))}}
if(p==='/edit-files')return Object.keys(files).map(key=>({key,filename:key+'.txt',title:key==='domains'?'Домены':'Адреса'}))
if(p.startsWith('/edit-files/')&&p.split('/')[2] in files){
let key=p.split('/')[2];if(typeof b.content==='string')files[key]=b.content;return {key,content:files[key],success:true}}
if(p==='/settings'&&m==='GET')return {...s,theme:'dark',timezone:'Europe/Moscow'}
if(p==='/configs'&&m==='GET')return c
if(p==='/configs'&&m==='POST'){let a={...c[0],...b,id:++counter,created_at:date(0),owner_username:users.find(v=>v.id===b.owner_id)?.username};c.unshift(a);return a}
if(x&&p==='/configs/'+id){if(m==='DELETE')c.splice(c.indexOf(x),1);else Object.assign(x,b);return x}
if(p==='/configs/visible-vpn-profiles')return {policy:{protocols:[...protocols,'amneziawg'],routes:['vpn','antizapret'],openvpn_groups:['udp','tcp']}}
if(p==='/users'&&m==='GET')return users
if(p==='/users'&&m==='POST'){let a={...users[1],...b,id:++counter};users.push(a);return a}
if(u&&p.endsWith('/provisioning')&&m==='GET')return {...s,user:{...s.user,...u,client_base_name:u.username,node_ids:[1],desired_protocols:['openvpn']},configs:lists.flat().filter(x=>x.owner_id===id).map(x=>({name:x.client_name,nodes:[{...x,config_id:x.id}]})),last_task:null,grace_hold:null}
if(u&&p==='/users/'+id){if(m==='DELETE'&&id!==1){users.splice(users.indexOf(u),1);lists.flat().filter(x=>x.owner_id===id).forEach(x=>{x.owner_id=null;x.owner_username=null})}else Object.assign(u,b);return u}
if(p==='/messages/threads')return threads
if(p==='/messages/unread-count')return {count:2}
if(p==='/messages/'+id){let a=chats[id]??=[];if(m==='GET')return a;let message={id:++counter,text:b.text||'Демо',direction:'out',created_at:date(0),admin_id:1};a.push(message);return {message,delivered:false,warning:'Демо без отправки'}}
if(p==='/client-access/policies')return Object.fromEntries(c.map((x,i)=>[x.client_name,Object.fromEntries(protocols.map(v=>[v,{is_blocked:!!x.blocked,block_mode:x.blocked?'permanent':'none',traffic_consumed_bytes:(80-i%70)*1073741824,traffic_consumed_human:(80-i%70)+' ГБ',traffic_limit_bytes:107374182400,traffic_limit_human:'100 ГБ',traffic_limit_period_days:30,access_days_left:x.cert_days_left,access_until:date(x.cert_days_left)}]))]))
if(p.startsWith('/client-access/')&&p.endsWith('block')){let item=c.find(x=>x.client_name===b.client_name);if(item)item.blocked=!p.endsWith('/unblock');return {message:'Демо'}}
if(p==='/monitoring/overview'){
let peers=c.filter((x,i)=>i%3!==2&&!x.blocked).map((x,i)=>({...x,common_name:x.client_name,virtual_address:'10.0.1.'+(i+1),real_address:'198.51.100.'+(i+1)+':4411',connected_since:date(-.02),bytes_received:3124131,bytes_sent:234256,transfer_tx:3124131,transfer_rx:456455,interface:'wg0',allowed_ips:'10.0.1.'+(i+1)+'/32',public_key:'demo'+i,online:true,is_online:true,latest_handshake:date(0)}))
return {...s,nodes_total:3,nodes_online:3,server_ip:node.host,node_id:node.id,node_name:node.name,services:['OpenVPN','WireGuard','AmneziaWG'].map(name=>({name,service:name,active:true,status:'active',enabled:true})),openvpn_clients:peers.filter(x=>x.vpn_type==='openvpn'),wireguard_peers:peers.filter(x=>x.vpn_type==='wireguard'),amneziawg2_peers:peers.filter(x=>x.vpn_type==='amneziawg2'),timestamp:date(0)}}
if(m!=='GET'&&!p.includes('ticket')&&!p.includes('/read')){notice('Демо · эта операция не выполняется на сервере');return {demoUnsupported:true}}
return s??{}
}
window.fetch=async(url,opt={})=>{let path=new URL(String(url),'https://demo.invalid').pathname.replace(/^.*?\/api/,'');let b={};try{b=JSON.parse(opt.body)}catch{}let m=opt.method||'GET';window.seen??=new Set();window.seen.add(m+' '+path);let data=api(path,m,b);return Response.json(data.demoUnsupported?{detail:'Операция недоступна в деморежиме'}:data,{status:data.demoUnsupported?400:200})}
window.WebSocket=window.EventSource=class extends EventTarget{close(){}send(){}readyState=0}
window.open=()=>{notice('Внешний переход отключён в демо');return null}
document.addEventListener('click',e=>{let a=e.target.closest('a');if(a&&a.href&&!a.getAttribute('href').startsWith('#')){e.preventDefault();notice('Ссылка отключена в демо')}},true)
window.addEventListener('error',e=>console.error(e.message))

