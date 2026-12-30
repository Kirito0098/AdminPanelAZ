// Relay only. Keep the existing URL values, including old links to ?tab=relay.
module.exports=(name,s)=>{
 if(!name.startsWith('Telegram')&&name!=='useTelegramSettings')return s
 if(name==='TelegramHero')return s.replace('Демо без отправки сообщений. Используйте вымышленные данные.', 'Общие настройки панели · Демо без отправки. Используйте вымышленные данные.')

 s=s.replaceAll('Бот и авторизация','Бот и вход').replaceAll('«Команды бота»','«Команды и связь»')
 if(name==='TelegramRecipientsPanel')return s
 .replace(/      <div className="flex flex-wrap items-start justify-between gap-3">[^]*?      <label htmlFor="notify-all-admins"/,'      <label htmlFor="notify-all-admins"')
 .replace(/      <Button type="button" variant="outline" size="sm" onClick=\{selectAllNotify\}>[^]*?<\/Button>/,'')
 .replace('Все — бэкапы','Архивы всем')
 .replace('Бэкапы как уведомления','Архивы тем же получателям')
 .replace('Группа или канал для бэкапов','Группа или канал для архивов')
 .replace('<span>Бэкапы</span>','<span>Архивы</span>')
 .replace(/Chat ID через запятую[^]*?личку администратора\./,'Укажите Chat ID через запятую.')
 .replace('grid grid-cols-1 gap-2 sm:grid-cols-2','nt-accounts')
 .replace(/\{notifyCount === 0 && recipientsAll && \([^]*?\n      \)\}/,'')
 .replace('Всем привязанным администраторам','Уведомления всем привязанным администраторам')

 if(name==='TelegramPage')return "import {useEffect as useTgEffect} from 'react';\n"+s
 .replace("const [tab, navigateTab]", "const [requested, navigateTab]")
 .replace('const activeTabMeta = TELEGRAM_TAB_META[tab]',`const tab=requested==='relay'?'interactive':requested
 const showRelay=()=>document.getElementById('tg-connection')?.scrollIntoView({block:'center'})
 useTgEffect(()=>{if(requested==='relay'&&!tg.loading)showRelay()},[requested,tg.loading])
 const visit=(next)=>{if(next==='relay'&&requested==='relay')showRelay();else navigateTab(next)}
 const names={bot:'Бот и вход',miniapp:'Mini App',interactive:'Команды и связь',notify:'Уведомления'}`)
 .replace('onNavigate={navigateTab}', 'onNavigate={visit}')
 .replaceAll('{TELEGRAM_TABS.map((item) =>','{TELEGRAM_TABS.filter(item=>item.id!=="relay").map((item) =>')
 .replace('{meta.label}', '{names[item.id]}')
 .replace('className="gap-1.5">','className="gap-1.5" data-dirty={tg.dirty[item.id]||undefined}>')
 .replace('<TabsContent key={item.id}', '<TabsContent forceMount hidden={tab!==item.id} key={item.id+tg.revision}')
 if(name==='useTelegramSettings')return s
 .replace('  const hasUnsavedChanges = useMemo',`  const [revision,reset]=useState(0)
  const [relayDraft,setRelayDraft]=useState(false)
  const [limitDraft,setLimitDraft]=useState(false)
  const dirty={interactive:relayDraft||limitDraft,
    bot:!!(settings&&(botToken||oidcClientSecret||botUsername!==settings.bot_username||authMethod!==normalizeAuthMethod(settings.auth_method)||oidcClientId!==(settings.oidc_client_id||'')||authMaxAge!==String(settings.auth_max_age_seconds||300))),
    notify:!!(settings&&(notifySettingsDirty||notifyEnabled!==settings.notify_enabled||notifyOnBackup!==settings.notify_on_backup||JSON.stringify(chatIds)!==JSON.stringify(savedChatIds(settings))))}
  const hasUnsavedChanges = useMemo`)
 .replace('useUnsavedGuard(hasUnsavedChanges)','useUnsavedGuard(hasUnsavedChanges||dirty.interactive)')
 .replace('    hasUnsavedChanges,','    hasUnsavedChanges:hasUnsavedChanges||dirty.interactive,dirty,resetDelivery:()=>{if(settings)applyDeliveryForm(settings);if(adminNotify)applyNotifyForm(adminNotify)},revision,setRelayDraft,setLimitDraft,')
 .replace('if (!options.keepBotForm) applyBotForm(tgResult.value)', 'if (!options.keepBotForm){applyBotForm(tgResult.value);setBotToken("");setOidcClientSecret("");setRelayDraft(false);setLimitDraft(false);reset(r=>r+1)}')
 if(name==='TelegramRelayCard')return s.replace('TelegramRelayCard({ settings, onSaved }','TelegramRelayCard({ settings, onSaved, onDraft }')
 .replace('const move =',`useEffect(()=>onDraft(changed||enabled!==!!settings.relay_node_ids.length),[changed,enabled,savedKey,onDraft])
  const move =`)
 .replace('useState<TelegramRelayCheck[]>([])','useState<TelegramRelayCheck[]>(settings.relay_check??[])')
 .replace('Связь с Telegram через узлы','Использовать узлы')
 .replace('Выключено — бот работает с Telegram напрямую.', 'Если прямой связи нет, панель может отправлять запросы к Telegram через выбранные серверы.')
 .replace('Добавьте хотя бы один узел и сохраните.', 'Добавьте узел и сохраните. После сохранения панель отключит webhook.')
 if(name==='TelegramBotRateLimitFields')return s.replace('TelegramBotRateLimitFields({ settings, onSaved }','TelegramBotRateLimitFields({ settings, onSaved, onDraft }')
 .replace('  const save =',`  const changed=maxCommands!==String(settings.bot_command_rate_max)||windowSeconds!==String(settings.bot_command_rate_window_seconds)
  useEffect(()=>onDraft(changed),[changed,onDraft])
  const save =`)
 if(name==='TelegramSettingsPanel'){
  const start=s.indexOf("      {activeTab === 'relay'")
  const end=s.indexOf("      {activeTab === 'notify'",start)
  if(start<0||end<0)throw Error('Missing relay settings')
  const bot=s.indexOf("{activeTab === 'bot'")
  const mini=s.indexOf("{activeTab === 'miniapp'",bot)
  const submit=s.slice(bot,mini).match(/<form onSubmit=(.*) className=/)?.[1]
  if(bot<0||mini<0||!submit)throw Error('Missing bot form')
  const groupStart=s.indexOf('{(tg.adminNotify?.groups?.length',end)
  const groupEnd=s.indexOf('\n              </div>',groupStart)
  const tail=s.indexOf('\n    </div>\n  )',groupEnd)
  if(groupStart<0||groupEnd<0||tail<0)throw Error('Missing notification groups')
  const notify="{activeTab==='notify'&&<NotifyDesk tg={tg}>"+s.slice(groupStart,groupEnd)+"</NotifyDesk>}"+s.slice(tail)
  return "import NotifyDesk from '../../../demo/relay/NotifyDesk';\nimport BotAccess from '../../../demo/relay/BotAccess';\n"+(s.slice(0,bot)+
    `{activeTab==='bot'&&<BotAccess tg={tg} domain={panelDomain} copyDomain={copyDomain} CopyField={CopyReadonlyField} submit=${submit}/>}`+s.slice(mini,start)+notify)
   .replace('Команды бота\n','Команды и связь\n')
   .replace('Интерактивный бот в личных сообщениях: команды, меню, заявки на доступ и inline-поиск конфигов','Выберите способ получения команд, настройте лимиты и приём заявок.')
   .replace('{!tg.settings?.relay_node_ids.length && (',`<section className="tg-connection" id="tg-connection">
    <div><h3>Получение команд</h3>{tg.relayEnabled&&<dl className="tg-facts"><div><dt>Режим</dt><dd>Опрос через узлы</dd></div><div><dt>Последний ответ</dt><dd>{tg.settings.relay_last_node||'Ожидается'}</dd></div><div><dt>Резервных узлов</dt><dd>{Math.max(0,tg.settings.relay_node_ids.length-1)}</dd></div></dl>}
    {!tg.settings?.relay_node_ids.length && (`)
   .replace(/\{tg.settings\?\.relay_node_ids.length \? \([^]*?<TelegramBotCommandsGuide \/>/,`{tg.relayEnabled&&<p>Панель опрашивает Telegram через выбранные узлы. Webhook отключён.</p>}
    </div><div><h3>Связь через узел</h3>
    {tg.settings&&<TelegramRelayCard settings={tg.settings} onSaved={tg.setSettings} onDraft={tg.setRelayDraft}/>}</div>
    </section>
    <TelegramBotCommandsGuide/>
    <div className="tg-policies"><section>{tg.settings&&<TelegramBotRateLimitFields settings={tg.settings} onSaved={tg.setSettings} onDraft={tg.setLimitDraft}/>}</section><section>`)
   .replace('<TelegramLinkedAccountsPanel','</section></div><TelegramLinkedAccountsPanel')
   .replace('sm:grid-cols-2 lg:grid-cols-3','sm:grid-cols-2 lg:grid-cols-3')
   .replace('<TelegramMiniAppGuide',`<div className="tg-checks"><strong>Перед запуском Mini App</strong><span>{tg.botConfigured?'✓ Бот настроен':'Укажите имя и токен бота'}</span><span>{tg.settings?.mini_app_url?.startsWith('https://')?'✓ Указан адрес HTTPS':'Проверьте адрес HTTPS'}</span><a href="#/settings/personal">Проверить привязку в профиле ↗</a></div>
    <TelegramMiniAppGuide`)
   .replace('login: LogIn,','login: LogIn, requests: Send,')
   .replace('const [collapsed, setCollapsed]', 'const [term,searchEvent]=useState("");const query=term.trim().toLowerCase();const [collapsed, setCollapsed]')
   .replace('<div className="tg-groups">',`<div className="tg-groups"><input className="tg-find" type="search" aria-label="Поиск событий" placeholder="Найти событие или группу" value={term} onChange={e=>searchEvent(e.target.value)}/>
    {!groups.some(g=>notifyGroupTitle(g.group,g.title).toLowerCase().includes(query)||g.keys.some(k=>eventsByKey[k]?.label.toLowerCase().includes(query)))&&<p className="py-3">Нет совпадений</p>}`)
   .replace('const isCollapsed = collapsed[group.group] !== false','const isCollapsed = query?false:collapsed[group.group] !== false')
   .replace('const title = notifyGroupTitle(group.group, group.title)',`const title = notifyGroupTitle(group.group, group.title)
    const shown=visibleKeys.filter(k=>title.toLowerCase().includes(query)||eventsByKey[k].label.toLowerCase().includes(query))
    if(!shown.length)return null`)
   .replace('visibleKeys.map((key)', 'shown.map((key)')
   .replace('checked={allOn}', 'disabled={shown.length!==total} checked={allOn}')
   .replace('aria-expanded={!isCollapsed}', 'disabled={!!query} aria-expanded={!isCollapsed}')
   .replaceAll('tg.notifySettingsDirty','tg.dirty.notify')
   .replace('md:grid-cols-2 2xl:grid-cols-3','')


 }
 if(name==='TelegramBotAuthGuide')return s.replace('в форму ниже','в форму выше')
 if(name==='TelegramAlerts')return s.replaceAll('Команды бота','Команды и связь')
 return s
}
