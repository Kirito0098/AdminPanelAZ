const now=new Date(),date=days=>new Date(+now+86400000*days).toISOString()
const nodes=['Амстердам','Франкфурт','Хельсинки'].map((name,i)=>({id:i+1,name,host:'203.0.113.'+(12+i),port:9100,status:'online',awg2_installed:true,is_local:!i,transport:'https',agent_version:'1.18.4',metadata:{},created_at:date(-120),updated_at:date(0)}))
let node=nodes[0],counter=5000
const users=Array.from({length:145},(_,i)=>({id:i+1,role:i?'user':'admin',username:i?['alex','anna','denis','ivan','max','olga','irina','sergey'][i-1]||'user_'+(1000+i):'admin',is_active:true,theme:'dark',timezone:'Europe/Moscow',panel_login_enabled:true,must_change_password:false,created_at:date(-180+i),access_until:i?date(i%14===4?-2:i%70+1):null,config_quota:10,can_create_configs:true,can_manage_configs:true}))
const protocols=['openvpn','wireguard','amneziawg2']
const lists=nodes.map((node,k)=>Array.from({length:[84,61,46][k]},(_,i)=>{
let owner=users[1+(k*65+i)%144]
return {id:100*k+i+1,owner_id:owner.id,owner_username:owner.username,client_name:owner.username+'-'+['router','macbook','iphone','pixel','office','laptop','ipad'][i%7],vpn_type:protocols[Math.floor(i/6)%3],cert_expire_days:365,cert_days_left:i%8===1?15:180-i,cert_expires_at:date(i%8===1?15:180-i),created_at:date(-30-i),updated_at:date(-2),tags:[],node_id:node.id,node_name:node.name,on_active_node:true,local_ip:'10.'+(k+1)+'.0.'+(i+2),description:i%9===0?'Основное устройство':null,profile_files:[]}}))
const threads=users.slice(1,7).map((u,i)=>({user_id:u.id,username:u.username,last_text:['Подскажите, как подключить второй телефон?','Хочу продлить доступ на месяц','Спасибо, всё работает!','Можно получить файл для роутера?','Подключение восстановилось','Когда закончится подписка?'][i],last_at:date(-i/24),last_direction:'in',last_message_id:i+1,unread_count:i<2?1:0}))
const chats=Object.fromEntries(threads.map(t=>[t.user_id,[{id:t.last_message_id,direction:'in',text:t.last_text,created_at:t.last_at,admin_id:null}]]))
// Файлы подключения: у OpenVPN и AWG 2.0 по два маршрута, у WireGuard ещё и вариант AmneziaWG 1.5
const profileFiles=x=>(x.vpn_type==='wireguard'?['wireguard','amneziawg']:[x.vpn_type]).flatMap(protocol=>['antizapret','vpn'].map(variant=>{let ext=protocol==='openvpn'?'.ovpn':protocol==='wireguard'?'-wg.conf':'-am.conf',filename=variant+'-'+x.client_name+ext;return {protocol,variant,filename,path:'/root/antizapret/client/'+protocol+'/'+variant+'/'+filename,download_filename:filename}}))
const ALL_GROUP='GROUP_UDP\\TCP',GB=1073741824,human=bytes=>bytes?(bytes/GB>=1?(bytes/GB).toFixed(1)+' GB':(bytes/1048576).toFixed(0)+' MB'):'0 B'
const files={domains:'example.org\nexample.com',addresses:'198.51.100.0/24'}
let timer
function notice(msg){let el=document.getElementById('demoNotice')||document.createElement('div');el.id='demoNotice';el.textContent=msg;document.body.appendChild(el);clearTimeout(timer);timer=setTimeout(()=>el.remove(),3000)}
const schema=(method,p)=>defaults[method+' '+p]??defaults[method+' '+p.replace(/\/\d+(?=\/|$)/g,'/~')]
function api(p,m,b,q){
const c=listFor(node),s=schema(m,p)
const result=operate(p,m,b,q,s,c)
if(result!==undefined)return result
if(p==='/auth/me')return users[0]
if(p==='/nodes')return nodes
if(p==='/nodes/active'||p.endsWith('/activate'))return {node,active:true}
if(p==='/awg2/health')return {installed:true,active:true}
if(p==='/awg2/status')return {installed:true,services_env:{VPN_IFACE:'vpn0',AZ_IFACE:'az0',VPN_PORT:'51820',AZ_PORT:'51821'},client_counts:{antizapret:8,vpn:16}}
if(p==='/edit-files')return Object.keys(files).map(key=>({key,filename:key+'.txt',title:key==='domains'?'Домены':'Адреса'}))
if(p==='/configs/visible-vpn-profiles')return {policy:{protocols:[...protocols,'amneziawg'],routes:['vpn','antizapret'],openvpn_groups:['udp','tcp']}}
if(p==='/monitoring/overview'){
let peers=c.filter(online).map((x,i)=>({...x,common_name:x.client_name,virtual_address:x.local_ip,real_address:'198.51.100.'+(i+1)+':4411',connected_since:date(-.02),bytes_received:3124131,bytes_sent:234256,transfer_tx:3124131,transfer_rx:456455,interface:'wg0',allowed_ips:x.local_ip+'/32',public_key:'demo'+i,online:true,is_online:true,latest_handshake:date(0)}))
return {...s,nodes_total:nodes.length,nodes_online:nodes.length,server_ip:node.host,node_id:node.id,node_name:node.name,services:['OpenVPN','WireGuard','AmneziaWG'].map(name=>({name,service:name,active:true,status:'active',enabled:true})),openvpn_clients:peers.filter(x=>x.vpn_type==='openvpn'),wireguard_peers:peers.filter(x=>x.vpn_type==='wireguard'),amneziawg2_peers:peers.filter(x=>x.vpn_type==='amneziawg2'),timestamp:date(0)}}
if(m!=='GET')return fault('Это действие требует сервера и отключено в демо')
return s??{}
}
