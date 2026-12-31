const now=new Date(),date=days=>new Date(+now+86400000*days).toISOString()
const nodes=['Амстердам','Франкфурт','Хельсинки'].map((name,i)=>({id:i+1,name,host:'203.0.113.'+(12+i),port:9100,status:'online',awg2_installed:true,is_local:!i,transport:'https',agent_version:'1.18.4',metadata:{},created_at:date(-120),updated_at:date(0)}))
let node=nodes[0],counter=5000
const users=Array.from({length:145},(_,i)=>({id:i+1,role:i?'user':'admin',username:i?['alex','anna','denis','ivan','max','olga','irina','sergey'][i-1]||'user_'+(1000+i):'admin',is_active:true,theme:'dark',timezone:'Europe/Moscow',panel_login_enabled:true,must_change_password:false,created_at:date(-180+i),access_until:i?date(i%14===4?-2:i%70+1):null,config_quota:10,can_create_configs:true,can_manage_configs:true}))
const protocols=['openvpn','wireguard','amneziawg2']
const lists=nodes.map((node,k)=>Array.from({length:[84,61,46][k]},(_,i)=>{
let owner=users[1+(k*65+i)%144]
return {id:100*k+i+1,owner_id:owner.id,owner_username:owner.username,client_name:owner.username+'-'+['router','macbook','iphone','pixel','office','laptop','ipad'][i%7],vpn_type:protocols[Math.floor(i/6)%3],cert_expire_days:365,cert_days_left:i%8===1?15:180-i,cert_expires_at:date(i%8===1?15:180-i),created_at:date(-30-i),updated_at:date(-2),tags:[],node_id:node.id,node_name:node.name,on_active_node:true,local_ip:'10.'+(k+1)+'.0.'+(i+2),description:i%9===0?'Основное устройство':null,profile_files:[]}}))
const threads=users.slice(1,65).map((u,i)=>({user_id:u.id,username:u.username,last_text:['Подскажите, как подключить второй телефон?','Хочу продлить доступ на месяц','Спасибо, всё работает!','Можно получить файл для роутера?','Подключение восстановилось','Когда закончится подписка?','Как перенести доступ на новый ноутбук?','Где найти QR-код?'][i%8],last_at:date(-i/24),last_direction:'in',last_message_id:1000-i,unread_count:i<2?1:0}))
const chats=Object.fromEntries(threads.map(t=>[t.user_id,[{id:t.last_message_id,direction:'in',text:t.last_text,created_at:t.last_at,admin_id:null}]]))
// Файлы подключения: у OpenVPN и AWG 2.0 по два маршрута, у WireGuard ещё и вариант AmneziaWG 1.5
const profileFiles=x=>(x.vpn_type==='wireguard'?['wireguard','amneziawg']:[x.vpn_type]).flatMap(protocol=>['antizapret','vpn'].map(variant=>{let ext=protocol==='openvpn'?'.ovpn':protocol==='wireguard'?'-wg.conf':'-am.conf',filename=variant+'-'+x.client_name+ext;return {protocol,variant,filename,path:'/root/antizapret/client/'+protocol+'/'+variant+'/'+filename,download_filename:filename}}))
const ALL_GROUP='GROUP_UDP\\TCP',GB=1073741824,human=bytes=>bytes?(bytes/GB>=1?(bytes/GB).toFixed(1)+' GB':(bytes/1048576).toFixed(0)+' MB'):'0 B'
const files=Object.fromEntries(editorCatalog.map(x=>[x.key,x.content]))
let timer
function notice(msg){let el=document.getElementById('demoNotice')||document.createElement('div');el.id='demoNotice';el.textContent=msg;document.body.appendChild(el);clearTimeout(timer);timer=setTimeout(()=>el.remove(),3000)}
const schema=(method,p)=>defaults[method+' '+p]??defaults[method+' '+p.replace(/\/\d+(?=\/|$)/g,'/~')]
// Local-only examples. The permission is global and files follow the active node.
let relayApps={}
const appDefaults={
  "openvpn": {
    "windows": "https://openvpn.net/client/",
    "mac": "https://openvpn.net/client/",
    "linux": "https://openvpn.net/community-downloads/",
    "android": "https://play.google.com/store/apps/details?id=net.openvpn.openvpn",
    "ios": "https://apps.apple.com/app/openvpn-connect/id590379981"
  },
  "wireguard": {
    "windows": "https://www.wireguard.com/install/",
    "mac": "https://apps.apple.com/app/wireguard/id1451685025",
    "linux": "https://www.wireguard.com/install/",
    "android": "https://play.google.com/store/apps/details?id=com.wireguard.android",
    "ios": "https://apps.apple.com/app/wireguard/id1441195209"
  },
  "amneziawg": {
    "windows": "https://github.com/amnezia-vpn/amneziawg-windows-client/releases",
    "mac": "https://amnezia.org/en/downloads",
    "linux": "https://amnezia.org/en/downloads",
    "android": "https://amnezia.org/en/downloads",
    "ios": "https://apps.apple.com/app/amneziawg/id6478942365"
  },
  "amneziawg2": {
    "windows": "https://github.com/amnezia-vpn/amneziawg-windows-client/releases",
    "mac": "https://amnezia.org/en/downloads",
    "linux": "https://amnezia.org/en/downloads",
    "android": "https://amnezia.org/en/downloads",
    "ios": "https://apps.apple.com/app/amneziawg/id6478942365"
  }
}
function portalAppLinks(){
 return Object.fromEntries(Object.entries(appDefaults).map(([protocol,links])=>
  [protocol,{...links,...relayApps[protocol]}]))
}
function api(p,m,b,q){
if(p==='/portal/app-links'){
 if(m==='PUT')relayApps=b.links||{}
 return {links:relayApps,defaults:appDefaults,warnings:[]}
}
if(p==='/routing/results'||p.startsWith('/routing/results/')){
 const files=['keenetic_wg','mikrotik_wg','tplink_ovpn'].map(key=>({key,filename:key+'-demo-'+node.id+'.txt',exists:true,line_count:3}))
 if(p==='/routing/results')return {files}
 const file=files.find(f=>p.endsWith('/'+f.key))
 return file?{...file,content:['# Демо · '+node.name+' · '+file.key,'192.0.2.0/24','198.51.100.0/24'].join('\n')}:fault('Файл не найден',404)
}
const c=listFor(node),s=schema(m,p)
const result=operate(p,m,b,q,s,c)
if(result!==undefined)return result
if(p==='/auth/me')return users[0]
if(p==='/nodes')return nodes
if(p==='/nodes/active'||p.endsWith('/activate'))return {node,active:true,ha:activeHa(node)}
if(p==='/edit-files')return editorCatalog.map(({key,filename,title})=>({key,filename,title}))
if(p==='/configs/visible-vpn-profiles')return {policy:{protocols:[...protocols,'amneziawg'],routes:['vpn','antizapret'],openvpn_groups:['udp','tcp']}}
if(p==='/monitoring/overview')return {...s,...snapshot(q)}
if(p==='/logs/openvpn-events')return vpnEvents()
if(m!=='GET')return fault('Это действие требует сервера и отключено в демо')
return s??{}
}

chats[2].unshift(...[
 'Добрый день! После обновления телефона не получается подключиться.',
 'Здравствуйте! Пришлите, пожалуйста, снимок экрана без ключей и личных данных.',
 'Вот что вижу при подключении.',
 'Откройте настройки профиля и включите автоматический выбор сети. Затем подключитесь заново.',
 'Получилось, спасибо!'
].map((text,i)=>({id:900+i,direction:i%2?'out':'in',text,created_at:date([-1.1,-1.09,-1.08,-1.07,-1.06][i]),attachment_url:i===2?'demo:network':null})))
// Long conversation for cursor pagination.
const topics=['телефона','планшета','роутера','ноутбука','второго устройства']
chats[4].unshift(...Array.from({length:104},(_,i)=>({
 id:100+i,direction:i%2?'out':'in',created_at:date(-52+Math.floor(i/2)+i%2/1440),
 text:i%2?'Да, обновлённый файл уже в личном кабинете.':'Можно обновить конфигурацию для '+topics[Math.floor(i/2)%topics.length]+'?'
})))
