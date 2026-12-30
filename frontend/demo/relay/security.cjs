// Relay only. Use the existing settings handlers and dialogs; render just the selected group.
module.exports=(name,s)=>{
 if(name==='SecretsRotationWizard'){
  return s.replace('<p className="text-xs text-muted-foreground">{item.description}</p>', '<p className="text-xs text-muted-foreground">{item.description}</p><small className="sc-date">Последняя замена · {item.relay_date||"нет данных"}</small>').replaceAll('Ротация секретов','Замена секретов')
   .replace(/Пошаговый мастер для SECRET_KEY[^]*?перезаписи .env\)/,'Демо показывает шаги замены. Используйте только вымышленные значения.')
   .replace('Оставьте поле пустым — будет сгенерировано случайное значение','Оставьте поле пустым для демонстрации автозамены')
   .replace('Введите новое значение','Введите тестовое значение')
   .replaceAll('placeholder="Опционально"','placeholder="Только тестовые данные"')
   .replace(/Вставьте (новый )?токен из @BotFather/g,'Укажите вымышленное значение для демо')
   .replace('123456789:ABCdef...', 'Только тестовые данные')
   .replace(/<SettingsAlert variant="info" title="Как это работает">[^]*?<\/SettingsAlert>/,'null')
   .replace(/Будет изменён <strong>[^]*?повторная ротация\./,'В демо изменится только отметка в списке. Реальные ключи останутся прежними.')
   .replace('Необратимая запись','Подтверждение замены')
 }
 const a=s.indexOf('      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">')
 const warning=s.indexOf('      {settings.ip_restriction_ineffective',a)
 const group1=s.indexOf('      <SectionGroupHeading',warning)
 const group2=s.indexOf('      <SectionGroupHeading',group1+1)
 const group3=s.indexOf('      <SectionGroupHeading',group2+1)
 const integrations=s.indexOf('      <SettingsCollapsible',group3)
 const secrets=s.indexOf('      <SecretsRotationWizard',integrations)
 const host=s.indexOf('      <ConfirmDialogHost',secrets)
 if([a,warning,group1,group2,group3,integrations,secrets,host].some(i=>i<0))throw Error('Security layout changed')
 const clean=block=>block.replace(/<SectionGroupHeading[^]*?\/>/,'').replaceAll('grid grid-cols-1 gap-3 md:grid-cols-2 md:items-stretch','sc-pair')
 const group=(id,body)=>'{part==="'+id+'"&&<div className="sc-body sc-'+id+'">'+clean(body)+'</div>}\n'
 const access=s.slice(warning,group2)
 const activity=s.slice(group3,integrations)
 const external=s.slice(integrations,secrets).replace(/<SettingsCollapsible[^]*?\n      >/,'').replace('</SettingsCollapsible>','')
 s=s.slice(0,a)+
  group('security',`<div className="sc-summary"><span data-on={ipRestrictionActive}>{ipRestrictionActive?'Ограничение включено':'Ограничение выключено'}</span><span>Ваш IP <b>{clientIp||'не определён'}</b></span>
   {clientIp&&!parseAllowlistInput(allowedIps).entries.includes(clientIp)&&<button type="button" onClick={()=>setAllowedIps([allowedIps.trim(),clientIp].filter(Boolean).join(', '))}>Добавить мой IP</button>}</div>`+access)+
  group('protection',s.slice(group2,group3))+
  group('activity',`<div className="sc-summary"><span>Веб-сессии <b>{sessionsError?'—':sessions.length}</b></span><span>Блокировки <b>{bansError?'—':bans.length}</b></span><button type="button" onClick={()=>{void loadSessions();void loadBans()}}>Обновить</button></div>`+activity)+
  group('integrations',`<div className="sc-summary">Демо · Данные остаются в браузере. Вводите только тестовые адреса и секреты.</div>`+external)+
  group('secrets',s.slice(secrets,host))+s.slice(host)
 return require('./security-controls.cjs')(s.replace('function SecurityTab()', 'function SecurityTab({part})')
  .replace('useUnsavedGuard(webhookDirty || auditDirty)',`const addressesChanged=!!settings&&allowedIps.trim()!==settings.allowed_ips.join(', ')
  const thresholdsChanged=Object.keys(limitsDraft).some(key=>limitsDraft[key]!==settings?.[key])
  useUnsavedGuard(webhookDirty||auditDirty||addressesChanged||thresholdsChanged)`)
  .replace('disabled={saving || Boolean(allowlistError)}','disabled={saving || !addressesChanged || Boolean(allowlistError)}')
  .replace('<Button onClick={save} disabled={saving}', '<Button onClick={save} disabled={saving||!thresholdsChanged}')
  .replace('disabled={revokingSession === s.session_id}', 'disabled={s.is_current||revokingSession === s.session_id}')
  .replace("{revokingSession === s.session_id ? '…' : 'Отозвать'}","{s.is_current?'Текущая':revokingSession === s.session_id?'…':'Завершить'}")
  .replace('Активные web-сессии','Веб-сессии').replace('Открытые вкладки. «Отозвать» сразу завершает сессию на сервере.','Устройства, с которых выполнен вход в панель.')
  .replace('Активные блокировки','Заблокированные адреса').replaceAll('Разблок.','Снять')
  .replace('Активных банов нет','Блокировок нет')
  .replace('Кто может открыть панель','Постоянный доступ')
  .replace('Временный доступ по IP','Временный доступ')
  .replace('Включите ограничение по IP слева — тогда здесь можно выдать временный доступ.','Сначала включите ограничение по IP. Затем можно выдать доступ на 1, 12 или 24 часа.')
  .replace('Разрешите вход только с доверенных адресов — особенно если панель доступна из интернета','Адреса и подсети, с которых разрешено открывать панель.')
  .replace('Разрешать вход только с указанных IP-адресов','Ограничить доступ по IP')
  .replace(/description="Остальные увидят страницу[^"]+"/,'description="Правило не распространяется на Mini App, страницы клиентов, публичные ссылки и вебхук бота."')
  .replace('Защита от перебора и сканирования','Повторные обращения с запрещённых адресов')
  .replace('Блокировать адреса, которые продолжают обращаться к закрытой панели','Блокировать повторные обращения')
  .replace('Блокировать «зависших» на странице отказа','Ограничить время на странице отказа')
  .replace('Журнал во внешнюю систему','Экспорт журнала').replace('title="Уведомления"','title="События по вебхуку"')
  .replace('Тестовое событие отправлено','Демо · событие не отправлено')
  .replace('Тест audit stream','Проверка в демо'))
}
