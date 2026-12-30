const fs=require('fs')
module.exports=(name,s)=>{
 const read=f=>fs.readFileSync(__dirname+'/'+f,'utf8').replace(/^\uFEFF/,'')
 if(name==='RemoteHostsCard')return s.replace(/Первый адрес \(прокси\) пишется[^]*?\(см\. docs\)\./,'Первый адрес станет точкой входа и для этих профилей. Порты сохранятся. Проверьте настройку прокси и проброс портов для AWG 2.0.')
 if(name==='OpenVpnPanelPage')return s.replace(/      <PageSectionHeader[^]*?      <OpenVpnPanelTab/,'      <OpenVpnPanelTab key={activeNode?.id}')
 if(name==='OpenVpnPanelTab'){
  return s.slice(0,s.indexOf('type OpenVpnPanelTabProps')).replace('@/components/proxy/RemoteHostsCard','relay-ov-addresses').replace('OpenVPN multihome (несколько IP на сервере)','Ответ с адреса подключения').replace('не на диске','нужна настройка').replace('на диске','активно').replace(/Нужно при нескольких публичных IPv4[^]*?«Восстановить»\./,'Если у узла несколько публичных IP, ответ придёт с того же адреса, к которому подключился клиент.').replace('После setup.sh директива пропала с диска.','После переустановки настройка есть в панели, но отсутствует на узле.')+read('OvDesk.tsx')
 }
 s=s.replace(/description: .\$\{parts.join.*$/m, 'description:<div className="ov-review"><strong>{nodeName}</strong>{mtuChanges.openvpn!=null&&<p>OpenVPN · {mtuLabel(state.mtu_openvpn)} → {mtuChanges.openvpn} байт</p>}{mtuChanges.wireguard!=null&&<p>WireGuard · {mtuLabel(state.mtu_wireguard)} → {mtuChanges.wireguard} байт</p>}<small>Перезапустятся только изменённые службы. Клиенты переподключатся.</small></div>,')
 .replace(/'Панель поправит server conf.*$/m,'<div className="ov-review"><strong>{nodeName}</strong><p>Несколько устройств · {duplicate?"Вкл":"Выкл"}</p><p>Подробные логи · {logs?"Вкл":"Выкл"}</p><small>Службы OpenVPN перезапустятся. Клиенты переподключатся.</small></div>,')
 .replace('Клиенты, у которых остались старые CBC-шифры, не подключатся.','После перезапуска клиенты с устаревшими шифрами CBC не подключатся.')
 s=s.replace(/\? 'DCO снижает.*$/m,"? compatText+' Службы OpenVPN перезапустятся. Клиенты переподключатся.'")
 if(!s.includes('const mtuLabel'))throw Error('OpenVPN handlers changed')
 s=s.replace('syncFieldsForAction(label)',"label==='snapshot'?['mtu','dco']:syncFieldsForAction(label)")
 return "import { apiFetch as ovFetch } from '@/api/http'\n"+s.slice(0,s.indexOf('  return (\n    <Card className="overflow-hidden">')).replace('nodeName, disabled = false','nodeName, disabled = false, tab, onChange')+read('OvTuning.inc')
}
