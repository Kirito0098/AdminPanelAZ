// Relay keeps the production hooks, permissions, forms and confirmation dialogs.
const queueWarning="Telegram сбросит очередь. Бот не получит команды и сообщения, которые ещё не успел обработать."
const openPanel=mode=>`window.dispatchEvent(new CustomEvent("relay-telegram-preview",{detail:{mode:"${mode}"}}))`
module.exports=(name,s)=>{
 if(name==='TelegramPage')return "import TelegramPreview from '../../demo/relay/TelegramPreview';\n"+s.replaceAll('className="space-y-5"','className="tg-page space-y-4"')
 .replace(/<TabsList className="[^"]+"/,'<TabsList className="tg-tabs"')
 .replace(/\{activeTabMeta && \([^]*?\n          \)\}/,'')
 .replace('<TelegramDisableSection />','{tab==="bot"&&<details className="tg-disable"><summary>Управление модулем</summary><TelegramDisableSection /></details>}')
 .replace('<TelegramAlerts tg={tg} />','<TelegramAlerts tg={tg} /><TelegramPreview tg={tg}/>')
 .replace('{meta.shortLabel}',"{{bot:'Бот',miniapp:'Mini App',interactive:'Команды',relay:'Узел',notify:'События'}[item.id]}")
 if(name==='TelegramHero')return s.slice(0,s.indexOf('    <PageSectionHeader')).replace('Всё работает','Настроен')+`
 <header className="az-head"><div><div className="flex items-center gap-3"><h1>Telegram</h1>{!tg.loading&&<Badge variant={status.variant}>{status.label}</Badge>}</div>
 <p>{tg.settings?.bot_username?'@'+tg.settings.bot_username.replace(/^@/,'')+' · ':''}Демо без отправки сообщений. Используйте вымышленные данные.</p></div>
 <div className="az-tools"><Button variant="outline" size="sm" disabled={!tg.settings||tg.loading} onClick={()=>${openPanel("diagnostics")}}>Диагностика</Button><a href={DOCS.telegram} target="_blank" rel="noreferrer">Инструкция</a>
 <Button variant="outline" size="sm" onClick={refresh} disabled={tg.loading}><RefreshCw size={15}/>{tg.loadError?'Повторить':'Обновить'}</Button></div>
 <ConfirmDialogHost dialogProps={dialogProps}/></header>)}`
 if(name==='TelegramOverviewCards')return s.slice(0,s.indexOf('  const tabCards:'))+`
 if(!tg.settings)return null
 const metrics=[
 ['bot','Вход',tg.loginConfigured?tg.settings.oidc_enabled?'OIDC':'Виджет':'Выключен',tg.loginConfigured],
 ['miniapp','Mini App',tg.miniAppReady?'Настроено':'Настроить',tg.miniAppReady],
 ['interactive','Команды',tg.interactiveEnabled?tg.commandsReady?'Включены':'Нет связи':'Выключены',tg.interactiveEnabled&&tg.commandsReady],
 ['relay','Связь',tg.relayEnabled?'Через узел':'Напрямую',!tg.relayError],
 ['notify','Уведомления',tg.savedNotifyEnabled?tg.hasNotifyRecipients?tg.notifyEventsEnabled+' из '+(tg.adminNotify?.events.length??0):'Нет получателей':'Выключены',tg.savedNotifyEnabled&&tg.hasNotifyRecipients]]
 return (<div className="tg-strip">{metrics.map(([id,title,value,ready])=><button key={id} onClick={()=>onNavigate(id)}><span>{title}</span><b data-ready={!!ready}>{value}</b></button>)}<Link to="/settings/personal"><span>Мой аккаунт ↗</span><b data-ready={profileLinked}>{profileLinked?'Привязан':'Привязать'}</b></Link></div>)}`
 if(name==='TelegramRelayCard')return s
 .replace('onClick={() => void save(order)}',`onClick={()=>settings.bot_token_set?confirm({title:settings.relay_node_ids.length?'Сохранить порядок узлов?':'Перейти на опрос через узлы?',description:'Панель отключит Webhook. ${queueWarning}',confirmLabel:'Сохранить узлы',onConfirm:()=>save(order)}):void save(order)}`)
 .replace("title: 'Если панель в РФ, бот может замолчать'", "title: 'Получение команд напрямую'")
 .replace(/children: 'После выключения подключите[^']+'/,`children: settings.bot_token_set&&settings.interactive_enabled?'Панель подключит Webhook. ${queueWarning}':'Для приёма команд включите бота и подключите Webhook.'`)
 .replace('Бот снова работает напрямую — подключите его к панели','Включена прямая связь')
 if(name==='TelegramSettingsPanel')return s
 .replace('{tg.notifyEnabled && (',`<Button type="button" size="sm" variant="outline" onClick={()=>${openPanel("history")}}>История доставки</Button>{tg.notifyEnabled && (`)
 .replace('onClick={() => void tg.handleRegisterWebhook()}',`onClick={()=>confirm({title:tg.webhookReady?'Переподключить Webhook?':'Подключить Webhook?',description:'${queueWarning}',confirmLabel:'Подключить',onConfirm:()=>tg.handleRegisterWebhook()})}`)
 .replace('Уведомления продолжат приходить.', 'Уведомления продолжат приходить. '+queueWarning)
 .replace('(checked) => void tg.handleSaveInteractive(checked)',`checked=>checked||!tg.settings?.bot_token_set?void tg.handleSaveInteractive(checked):confirm({title:'Выключить команды?',description:'${queueWarning}',confirmLabel:'Выключить',onConfirm:()=>tg.handleSaveInteractive(false)})`)
 .replace('(e) => void tg.handleSaveBot(e)',`e=>{e.preventDefault();if(tg.botToken&&tg.settings?.bot_token_set)confirm({title:'Заменить токен бота?',description:'${queueWarning}',confirmLabel:'Заменить',onConfirm:()=>tg.handleSaveBot(e)});else void tg.handleSaveBot(e)}`)
 .replace('window.location.hostname',"(window.location.hostname||'panel.example.test')").replace('<div className="space-y-4">\n      <ConfirmDialogHost','<div className="tg-pane" data-section={activeTab}>\n      <ConfirmDialogHost')
 .replaceAll('<CardHeader>','<CardHeader className="tg-header">').replaceAll('<CardContent>', '<CardContent className="tg-body">').replaceAll('<CardContent className="space-y-4">','<CardContent className="tg-body space-y-4">')
 .replace('className="space-y-6">\n              <div className="space-y-4">','className="tg-bot">\n              <div className="space-y-4">')
 .replace('Отправить тестовое сообщение','Проверить настройки').replace('Проверить — отправить тест','Проверить без отправки')
 .replace('Токен и имя из BotFather, способ входа через Telegram и проверка настройки','Для замены токена заполните поле и сохраните настройки.')
 .replace('collapsed[group.group] === true','collapsed[group.group] !== false')
 .replace("{group.group === 'nodes_ha'", "{!isCollapsed&&group.group === 'nodes_ha'")
 .replace('className="divide-y divide-border/60"', 'className="tg-groups"')
 .replace('className="space-y-5">\n              <div className="space-y-3">','className="space-y-5 tg-notify">\n              <div className="tg-master">')
 .replace('<p className="text-sm font-medium">Сообщения от бота</p>','')
 .replace('Отправлять уведомления администратору','Уведомления').replace('Общий переключатель — без него события не приходят в Telegram','Сообщать о выбранных событиях')
 .replace('Присылать резервные копии в Telegram','Резервные копии')
 .replace('Telegram\n                </CardTitle>', 'Уведомления\n                </CardTitle>')
 .replace('Кому уходят сообщения бота: получатели, типы событий и NOC-сводки','Выберите получателей и события. Тест откроет пример сообщения.')
 .replace(/Строка — вкл[^]*?Telegram\./, 'Раскройте группу для настройки отдельных событий. Переключатель справа меняет всю группу.')
 .replace(/Текстовая сводка — ежедневно[^]*?получателям\./,'Посмотрите пример отчёта. Расписание задаётся в профиле.')
 .replaceAll('Отправка...', 'Проверка...')
 .replace(/<div className="flex flex-wrap gap-2">\s*\{tg.settings\?\.bot_token_set[^]*?<\/div>/,'{tg.settings?.bot_token_set && <Badge variant="secondary">Токен сохранён</Badge>}')
 .replace(/<div className="space-y-4 rounded-lg border bg-muted\/20 p-4">\s*<p className="text-sm font-medium">Настройка OpenID Connect<\/p>/,'<div className="tg-oidc space-y-4">')
 .replace('className="flex flex-wrap gap-2 border-t pt-4"','className="tg-save flex flex-wrap gap-2 border-t pt-4"')
 .replace('Сколько заявок может ждать ответа (0 — без лимита).','Сколько заявок может ждать ответа. Укажите 0, чтобы снять лимит.')
 .replace('Отправить пример:', 'Посмотреть пример ·')
 .replace(/После подключения webhook Telegram[^]*?api.telegram.org\/\)\./,'Для прямой связи панель должна быть доступна по HTTPS. Если Telegram недоступен с сервера, настройте связь через узел.')
 .replace('Не уведомлять, пока узел offline меньше (мин)','Задержка уведомления о недоступности узла, мин')
 .replace('Алерт уйдёт только после непрерывного offline дольше порога.', 'Сообщение появится, если узел не отвечает дольше указанного времени.')
 if(name==='TelegramLinkedAccountsPanel')return "import {useState as useFilter} from 'react';\n"+s
 .replace('const handleUnlink =','const [query,search]=useFilter("");const shown=accounts.filter(x=>(x.username+" "+x.telegram_id).toLowerCase().includes(query.trim().toLowerCase()));const handleUnlink =')
 .replace('{accounts.length === 0 ? (','{accounts.length>0&&<input className="tg-find" placeholder="Поиск по имени или Telegram ID" aria-label="Поиск привязанных аккаунтов" type="search" value={query} onChange={e=>search(e.target.value)}/>}{!shown.length&&accounts.length>0?<p>Нет совпадений</p>:accounts.length === 0 ? (')
 .replace('accounts.map((user)','shown.map((user)').replace('overflow-hidden rounded-lg border bg-background/50','tg-users')
 if(name==='useTelegramSettings')return s.replace('тест отправится сохранённым получателям','пример использует сохранённый список получателей').replace(/success\(result.message \|\| '[^']+'\)/g,'void result').replace("success('Тестовое сообщение отправлено получателям бэкапов')","void 0").replace('Webhook зарегистрирован','Демо · webhook подключён').replace('Webhook удалён','Демо · webhook отключён')
 return s
}
