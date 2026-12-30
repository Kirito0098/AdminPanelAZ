// Relay only. Keep the panel's guards, confirmations and request lifecycle.
module.exports=(name,s)=>{
 if(name==='awg2')return s.replace(/return openTicketEventSource\([^]*?\n\}/,`let i=0
 const steps=[{event:'start',mode:options.mode,argv:[]},{event:'log',line:'Демо · проверка компонентов'},{event:'log',line:'Сценарий завершён без изменений на сервере'},{event:'done',success:true,return_code:0}]
 const timer=setInterval(()=>{onEvent(steps[i++]);if(i===steps.length)clearInterval(timer)},380)
 return {close:()=>clearInterval(timer)}
}`).replace(/return apiFetchResponse\(.*/,`return Promise.resolve(new Response('Relay · AWG 2.0 · Демонстрация экспорта. Данных для восстановления нет.',{headers:{'Content-Disposition':'attachment; filename="awg2-demo.txt"'}}))`)
 if(name==='Awg2Page')return s.replace('className="space-y-6"','className="aw-page space-y-4" key={activeNodeId}')
 .replace(/\{ready && \(\s*<SettingsAlert[^]*?\n      \)\}/,'')
 .replace(/<TabsList className="[^"]+"/,'<TabsList className="aw-tabs"')
 .replace('Бэкап','Резервная копия')
 .replace('<Awg2HelpStub health={health} />',`<Awg2HelpStub health={health} />
 <details className="aw-example"><summary>Демо · как выглядит первая установка</summary>
 <Awg2InstallPrompt health={{...health,installed:false}} activeNode={activeNode} readonly={haReplicaReadonly} onInstalled={()=>void load()} /></details>`)
 if(name==='Awg2Hero')return s.replace(/<PageSectionHeader[^]*?actions=\{\s*<>/,`<header className="az-head">
 <div><div className="flex items-center gap-3"><h1>AWG 2.0</h1><Badge variant={status.variant}>{status.label}</Badge></div>
 <p className="text-sm text-muted-foreground"><a className="text-primary" href="https://github.com/blindtechnique/az-awg2" target="_blank" rel="noreferrer">az-awg2 ↗</a> · {health?.group ? health.group.group_name+' · '+(readonly?'реплика':'основной узел')+' · ':''}{activeNode?.name}</p></div>
 <div className="az-tools"><a href={DOCS.awg2} target="_blank" rel="noreferrer">Инструкция</a>`).replace(/<\/>\s*\}\s*\/>/,'</div></header>').replace('Обновить данные','Проверить статус')
 if(name==='Awg2OverviewCards')return s.slice(0,s.indexOf('  const stateAccent'))+`
 return <div className="aw-nets">{[['AntiZapret',azIfacePort,azSubnet,status?.client_counts?.antizapret],['VPN',vpnIfacePort,vpnSubnet,status?.client_counts?.vpn]].map(([label,port,sub,count])=>
 <Link key={label} to="/" className="aw-net"><div><b>{label}</b><span>{sub||'—'}</span></div><div><span>Интерфейс · порт</span><code>{port}</code></div><div><span>Клиенты</span><b>{count??'—'} ↗</b></div></Link>)}</div>
}`
 if(name==='ObfuscationTab'){
 const a=s.indexOf('      {CHANGE_CLOSED'),b=s.indexOf('      {reimportAlert',a),c=s.indexOf('      <Card>',b),d=s.indexOf('      <Card>',c+10)
 if(a<0||d<0)throw Error('AWG layout')
 return s.slice(0,a)+s.slice(b,c)+s.slice(d).replace('Активные параметры на узле после последнего применения или перегенерации','{[profile?.preset,profile?.template,profile?.fp].filter(Boolean).join(" · ")}')
 .replace('      </Card>\n    </div>',`      </Card>
 <details className="aw-example"><summary>Смена профиля временно недоступна</summary>
 <p>Панель блокирует смену параметров. Сервер сохранил бы прежний профиль, и клиенты потеряли бы подключение.</p>
 ${s.slice(c,d)}</details>
    </div>`)
 }
 if(name==='RoutesTab')return s.replace(/Overlay AZ-AWG2[^]*?QR\./,'Проверьте, где изменились сети AntiZapret. После обновления передайте клиентам новые файлы .vpn или QR-коды.').replace('{client.name}</TableCell>','{client.name}{client.changed && <details><summary className="text-xs text-primary cursor-pointer">Сети</summary>{[...client.added.map(x=>"＋ "+x),...client.removed.map(x=>"− "+x)].map(x=><div key={x} className="text-xs">{x}</div>)}</details>}</TableCell>')
 if(name==='BackupTab')return s.replace('Бэкап AWG 2.0','Резервная копия AWG 2.0').replace('узкий слой','Только AWG 2.0').replace(/Экспорт только[^]*?<\/p>/,'В демо скачивается текстовый пример без ключей и данных для восстановления.</p>').replace('Скачать бэкап','Скачать пример').replace('Бэкап AWG 2.0 скачан','Пример скачан').replace(/<SettingsAlert[^]*?<\/SettingsAlert>/,'<SettingsAlert variant="info" title="Восстановление">Откройте «Настройки → Резервные копии» и выберите архив панели с компонентом AWG 2.0. Для полного восстановления панели одного экспорта AWG недостаточно.</SettingsAlert>')
 if(name==='Awg2HelpStub')return s.replace('space-y-1.5 text-muted-foreground','aw-help text-muted-foreground').replace('Vs AZ-WARP:', 'Чем отличается AZ-WARP').replace('WARP точечно гонит','AZ-WARP направляет').replace('Vs стоковый AmneziaWG:', 'Отличия от AmneziaWG').replace('Backup:', 'Резервная копия').replace('«Бэкап»','«Резервная копия»').replace(/Вкладки: обфускация[^]*?SSH\./,'Для первичной настройки сервера и перезагрузки используйте SSH. На репликах HA установка выполняется отдельно.')
 if(name==='Awg2InstallDialog')return s.replace('Панель запускает upstream install.sh на активном узле и показывает live-лог выполнения.', 'Установка и обновление используют скрипт проекта az-awg2. Ход операции появится в журнале.').replace(/<DialogContent /,'<DialogContent data-aw-dialog="" ').replace('<DialogHeader>','<DialogHeader><span className="text-xs text-primary">Демо · команды на сервере не выполняются</span>')
 return s
}
