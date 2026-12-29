// Keyboard-accessible route finder for the standalone preview.
const pages=[
 ['Клиенты',''],['Абоненты','users'],['Карточка абонента · alex','users/2'],['Сообщения','messages'],['Портал клиента','p/demo'],
 ['Наблюдение','monitoring'],['Службы','monitoring?tab=services'],['Трафик','monitoring?tab=traffic'],['Ресурсы сервера','monitoring?tab=resources&scope=host'],['Журналы','monitoring?tab=logs'],
 ['Узлы','nodes'],['Прокси','proxy'],['Маршрутизация','routing'],['AntiZapret','protocols/antizapret'],['OpenVPN','protocols/openvpn'],['AZ-WARP','protocols/warper'],['AWG 2.0','protocols/awg2'],['Telegram','telegram'],['Редактор файлов','edit-files'],['Настройки','settings'],
 ...Object.entries({personal:'Мой профиль',users:'Пользователи панели',security:'Защита входа',config_delivery:'Выдача VPN-профилей',maintenance:'Обслуживание VPN',backup:'Резервные копии',monitoring:'Нагрузка и уведомления',panel_notify:'Уведомления в панели',vpn_network:'Адрес сайта и HTTPS',modules:'Разделы панели',updates:'Обновление панели',panel_ops:'Перезапуск',tests:'Диагностика',support:'Поддержка'}).map(([k,label])=>[label,'settings/'+k])
]
function mountGuide(){
 const button=document.createElement('button')
 button.id='relay-guide';button.textContent='ДЕМО';button.title='Все страницы демо · Ctrl + K'
 button.setAttribute('aria-label','Страницы демо')
 const modal=document.createElement('dialog')
 modal.id='relay-picker';modal.setAttribute('aria-label','Страницы демо')
 modal.innerHTML='<form method="dialog"><strong>Страницы демо</strong><button aria-label="Закрыть">×</button></form><input type="search" placeholder="Поиск по разделам" aria-label="Поиск по разделам"><nav></nav><p>Данные тестовые. Перезагрузка сбрасывает изменения. Отправка сообщений и команды сервера отключены. Используйте вымышленные данные.</p>'
 const search=modal.querySelector('input'),nav=modal.querySelector('nav')
 const filter=()=>{
  nav.replaceChildren()
  pages.forEach(([name,path],i)=>{
   if(!name.toLowerCase().includes(search.value.trim().toLowerCase()))return
   const a=document.createElement('a')
   a.href='#/'+path;a.textContent=name
   const meta=document.createElement('small');meta.textContent=String(i+1).padStart(2,'0')
   a.prepend(meta);a.onclick=()=>modal.close()
   nav.appendChild(a)
  })
  if(!nav.children.length)nav.textContent='Нет совпадений'
  nav.scrollTop=0
 }
 button.onclick=()=>{search.value='';filter();modal.showModal();search.focus()}
 search.oninput=filter
 search.onkeydown=e=>{if(e.key==='Enter')nav.firstElementChild?.click()}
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

function clientView(){
 const path=location.hash.split('?')[0]; const people=/^#\/users(?:\/|$)/.test(path)
 document.body.toggleAttribute('data-people',people)
 document.body.toggleAttribute('data-clients', people||/^#?\/?$/.test(path))
}
if(typeof document.body?.toggleAttribute==='function'){
 clientView()
 window.addEventListener('hashchange',clientView)
}

