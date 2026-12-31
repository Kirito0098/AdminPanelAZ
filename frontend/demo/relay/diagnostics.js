// Local fixtures shared by diagnostics and the maintenance summary.
window.relayCheckMode='normal'
window.relayServerScenario='normal'
window.relayChecks=[
 ['systemd','Автозапуск панели','Служба adminpanelaz запущена и включена в автозагрузку.'],
 ['files','Файлы и база данных','Файлы настроек, скрипты и база данных доступны.'],
 ['https','HTTPS и домен','Сертификат panel.example.test действителен ещё 64 дня.'],
 ['port','Порт приложения','Внутренний порт панели отвечает.'],
 ['http','Доступность панели','Панель ответила по HTTPS · HTTP 200.'],
 ['nginx','Обратный прокси','Nginx передаёт запросы на внутренний порт панели.'],
 ['firewall','Защита сети','Панель доступна только через домен.']
]
function diagnosticsReport(ids){
 const mode=window.relayCheckMode
 if(mode==='timeout')return fault('Время ожидания истекло',504)
 const results=window.relayChecks.filter(([id])=>!ids||ids.includes(id)).map(([id,title,detail])=>{
  const duration_ms=({systemd:65,files:48,https:162,port:52,http:mode==='failure'?380:130,nginx:94,firewall:66})[id]
  const check={id,title,duration_ms,category:id,status:'ok',detail}
  if(mode==='failure'&&id==='nginx')Object.assign(check,{status:'fail',detail:'Nginx направляет запросы на другой порт.',hint_ru:'Сверьте порт приложения и адрес upstream в конфигурации Nginx. Проверьте конфигурацию перед применением.'})
  if(mode==='failure'&&id==='http')Object.assign(check,{status:'fail',detail:'panel.example.test вернул HTTP 502.',hint_ru:'Внутренний порт отвечает. Проверьте направление запросов в Nginx.'})
  if(mode==='warning'&&id==='firewall')Object.assign(check,{status:'warn',detail:'Панель открывается по IP в обход домена.',hint_ru:'Убедитесь, что все администраторы и интеграции используют домен.',action:{id:'close_ip_access',label:'Закрыть доступ по IP'}})
  return check
 })
 const count=s=>results.filter(r=>r.status===s).length
 return {duration_ms:results.reduce((n,r)=>n+r.duration_ms,0),success:!count('fail'),install_dir:'/demo',service_name:'adminpanelaz',summary:{ok:count('ok'),warn:count('warn'),fail:count('fail'),has_failures:!!count('fail')},results,steps:results.map(check=>({...check,description:check.detail,checks:[check]})),recommended_commands:count('fail')?['nginx -t','journalctl -u nginx -n 30 --no-pager']:[]}
}
function serverPreview(method,body){
 const steps=window.relayServerSteps??[]
 if(method==='POST'){
  const applied=steps.filter(step=>step.available&&body.steps?.includes(step.key))
  if(!applied.length)return fault('Выберите доступные настройки')
  const rows=applied.map(({key,label})=>{
   const failed=window.relayServerScenario==='failure'&&key==='systemd'
   return {step:key,label,status:failed?'ошибка':'ok',detail:failed?'Файл службы занят. Повторите этот шаг.':'Настройка применена'}
  })
  window.relayServerSteps=steps.filter(s=>!rows.some(r=>r.step===s.key&&r.status==='ok'))
  if(rows.some(r=>r.status==='ошибка'))window.relayServerScenario='normal'
  return task('server_config',{success:rows.every(r=>r.status==='ok'),rows})
 }
 const nginx=steps.some(s=>s.key==='nginx')
 const risk=nginx&&window.relayServerScenario==='risk'
 const changes={
  nginx:[window.relayCheckMode==='failure'?'Неверный порт upstream':'Старая конфигурация','Проксирование на порт панели'],
  systemd:['Прежние файлы служб','Обновлённые файлы служб'],
  apt:['Отсутствуют зависимости','Зависимости установлены'],
  firewall:['Нет правила для HTTPS','Разрешён TCP 443'],
  ddns:['Проверка раз в час','Проверка каждые 15 минут']
 }
 const details=Object.fromEntries(steps.map(({key,label})=>[label,{removed:[changes[key][0]],added:[changes[key][1]],info:[],why:[]}]))
 return {steps,pending:steps.length,details,sections:{add:[],change:steps.map(s=>s.label),recheck:[],keep:['VPN-узлы','Сайты на других доменах'],remove:[],effect:['Сеанс панели сохранится']},
  nginx_impact:{nginx_seen:true,panel_domain:'panel.example.test',vhosts:[{host:'panel.example.test',role:'panel',same_domain:true,will_change:nginx},{host:'site.example.test',role:'other',same_domain:false,will_change:false}],foreign_locations:risk?[{path:'/shop',project:'Магазин'}]:[],global_changes:[],warnings:risk?['На домене панели есть путь /shop. Замена конфигурации может нарушить работу магазина.']:[],status_openvpn:null,integration_mode:'dedicated_vhost'}}
}
