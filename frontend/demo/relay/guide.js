// Keyboard-accessible route finder for the standalone preview.
const pages=[
 ['Клиенты',''],['Абоненты','users'],['Карточка абонента · alex','users/2'],['Обращения','messages'],['Портал клиента','p/demo'],
 ['Наблюдение','monitoring'],['Службы','monitoring?tab=services'],['Трафик','monitoring?tab=traffic'],['Ресурсы сервера','monitoring?tab=resources&scope=host'],['Журналы','monitoring?tab=logs'],
 ['Инфраструктура · Обзор','nodes'],['Проверить маршрут · Инфраструктура','nodes?action=diagnose','диагностика маршрута проверка маршрута проверить маршрут проверка связи'],['VPN-узлы','nodes?tab=nodes'],['Прокси','nodes?tab=proxy'],['HA-группы','nodes?tab=ha'],['Схема','nodes?tab=map'],['История инфраструктуры','nodes?tab=history'],['Настройки инфраструктуры','nodes?tab=settings'],['Маршрутизация','routing'],['DNS','dns'],['AntiZapret','protocols/antizapret'],['OpenVPN','protocols/openvpn'],['AZ-WARP','protocols/warper'],['AWG 2.0','protocols/awg2'],['Telegram','telegram'],['Редактор файлов','edit-files'],['Настройки','settings'],
 ...Object.entries({personal:'Мой профиль',users:'Пользователи панели',security:'Защита входа',config_delivery:'Выдача VPN-профилей',maintenance:'Обслуживание VPN',backup:'Резервные копии',monitoring:'Уведомления · Пороги и правила',panel_notify:'Уведомления · Получатели в панели',vpn_network:'Домен и HTTPS',modules:'Функции панели',updates:'Обновление панели',panel_ops:'Перезапуск',tests:'Диагностика',support:'Поддержка'}).map(([k,label])=>[label,'settings/'+k]),
 ['Хранение данных','settings/maintenance?part=storage','автоочистка сроки geoip журнал метрики']
]
function mountGuide(){
 const button=document.createElement('button')
 button.id='relay-guide';button.textContent='ДЕМО';button.title='Все страницы демо · Ctrl + K'
 button.setAttribute('aria-label','Страницы демо')
 const modal=document.createElement('dialog')
 modal.id='relay-picker';modal.setAttribute('aria-label','Страницы демо')
 modal.innerHTML='<form method="dialog"><strong>Страницы демо</strong><button aria-label="Закрыть">×</button></form><input type="search" placeholder="Поиск по разделам и сценариям" aria-label="Поиск по разделам"><nav></nav><p>Данные тестовые. Перезагрузка сбрасывает изменения. Отправка сообщений и команды сервера отключены. Используйте вымышленные данные.</p>'
 const scenario=document.createElement('label')
 scenario.className='watch-demo'
 scenario.innerHTML='Наблюдение<select aria-label="Сценарий наблюдения"><option value="normal">Штатная работа</option><option value="empty">Нет данных</option><option value="fault">Частичный отказ</option><option value="ha-error">Ошибка синхронизации HA</option><option value="stress">Высокая нагрузка</option><option value="signals">Аномалии клиентов</option></select>'
 const modes=scenario.querySelector('select')
 modes.onchange=()=>{
  window.watchMode=modes.value
  setHaScenario(modes.value)
  window.dispatchEvent(new Event('relay-watch-mode'))
  modal.close()
  if(modes.value==='ha-error'){location.hash='/nodes?tab=ha';return}
  if(!location.hash.startsWith('#/monitoring')&&!location.hash.startsWith('#/nodes'))location.hash='/monitoring'
 }
 modal.querySelector('nav').before(scenario)
 const az=document.createElement('label')
 az.className='watch-demo'
 az.innerHTML='AntiZapret<select aria-label="Сценарий AntiZapret"><option value="normal">Штатная работа</option><option value="loading">Загрузка конфигурации</option><option value="offline">Узел недоступен</option><option value="empty">Нет параметров</option><option value="partial">Часть данных недоступна</option><option value="replica">Ошибка на реплике HA</option></select>'
 const azSelect=az.querySelector('select')
 azSelect.onchange=()=>{
  modal.close()
  window.azScenario=azSelect.value
  if(location.hash!=='#/protocols/antizapret')location.hash='/protocols/antizapret'
  window.dispatchEvent(new Event('relay-az-mode'))
 }
 modal.querySelector('nav').before(az)
 const search=modal.querySelector('input'),nav=modal.querySelector('nav')
 const shortcuts=[
 ['Настройки · Узел','settings?scope=node','узлы параметры vpn'],
 ['Резервные копии · Данные узла','settings/backup?part=nodeBackup','архив узел antizapret'],
 ['Портал · Истёк доступ','p/demo-expired','продление ключ'],
 ['Портал · Блокировка','p/demo-blocked','заблокирован'],
 ['Портал · Нет связи с узлом','p/demo-offline','недоступен'],
 ['Портал · Лимит трафика','p/demo-limit','исчерпан'],
 ['Портал · Нет профилей','p/demo-empty'],
 ['Портал · Уведомление','p/demo-banner'],
 ['Портал · Ссылка отозвана','p/demo-revoked'],
 ['Службы VPN','settings/maintenance?part=services','перезапуск службы openvpn wireguard'],
 ['Управление сервером','settings/maintenance?part=reboot','перезагрузка ос reboot'],
 ['Приложения портала','settings/config_delivery?part=apps','ссылки скачать приложение wireguard amneziawg'],
 ['Файлы маршрутов','settings/config_delivery?part=routes','роутер keenetic mikrotik tp-link'],
 ]
 const filter=()=>{
  nav.replaceChildren()
  const query=search.value.trim().toLowerCase()
  const results=query?pages.concat(shortcuts):pages
  results.forEach(([name,path,aliases=''],i)=>{
   if(!(name+' '+aliases).toLowerCase().includes(query))return
   const a=document.createElement('a')
   a.href='#/'+path;a.textContent=name
   const meta=document.createElement('small');meta.textContent=i>=pages.length?'↳':String(i+1).padStart(2,'0')
   a.prepend(meta);a.onclick=()=>modal.close()
   nav.appendChild(a)
  })
  if(query)for(const option of modes.options){
   if(!option.text.toLowerCase().includes(query))continue
   const link=document.createElement('a')
   link.href=option.value==='ha-error'?'#/nodes?tab=ha':'#/monitoring'
   link.textContent=option.text+' · сценарий'
   link.onclick=e=>{
    e.preventDefault()
    if(option.value!=='ha-error'&&location.hash.startsWith('#/nodes'))location.hash='/monitoring'
    modes.value=option.value
    modes.dispatchEvent(new Event('change'))
   }
   nav.appendChild(link)
  }
  if(!nav.children.length)nav.textContent='Нет совпадений'
  nav.scrollTop=0
 }
 button.onclick=()=>{azSelect.value=window.azScenario||'normal';search.value='';filter();modal.showModal();search.focus()}
 search.oninput=filter
 search.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();nav.firstElementChild?.click()}}
 document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.code==='KeyK'){e.preventDefault();modal.open?modal.close():button.click()}})
 document.body.append(modal)
 const place=()=>{
  const header=document.querySelector('header')
  const target=header||document.body
  if(button.parentNode!==target)target.prepend(button)
 }
 place()
 new MutationObserver(place).observe(document.getElementById('root'),{childList:true,subtree:true})
}
if(typeof document.createElement==='function')mountGuide()

// Register before HashRouter so a cancelled history traversal cannot unmount the editor.
if(typeof window.addEventListener==='function'){
 window.addEventListener('popstate',event=>window.relayGuardPop?.(event),true)
}

function clientView(){
 const path=location.hash.split('?')[0]; const people=/^#\/users(?:\/|$)/.test(path)
 document.body.toggleAttribute('data-people',people)
 document.body.toggleAttribute('data-clients', people||/^#?\/?$/.test(path))
}
if(typeof document.body?.toggleAttribute==='function'){
 clientView()
 window.addEventListener('hashchange',clientView)
}

