// Demo-only presentation around existing panel actions and validation.
module.exports=function tools(name,s){
 function patch(a,b){
  const next=s.replace(a,()=>b)
  if(next===s)throw Error(name+' reference changed: '+a)
  s=next
 }
 if(name==='NodeActions'){
  const start=s.indexOf('      {!isProxy && !isReplica')
  const agent=s.indexOf('      {!isProxy && !node.is_local',start)
  const danger=s.indexOf('      {!isProxy && !node.is_local',agent+1)
  const transport=s.indexOf('      {!node.is_local && (',danger)
  const assign=s.indexOf('      {onAssignToUsers && (',transport)
  const remove=s.indexOf('      {!node.is_local && (',assign)
  const end=s.indexOf('\n    </div>',remove)
  if([start,agent,danger,transport,assign,remove,end].includes(-1))throw Error('Missing node controls')
  const key=s.slice(transport,assign).match(/\{!isProxy && \(\s*<Button[\s\S]*?<\/Button>\s*\)\}/)[0]
  const link=s.slice(transport,assign).replace(key,'')
  const actions=s.slice(start,agent)+s.slice(assign,remove)
  s=s.slice(0,start)+'<div className="nx-actions"><div><h4>Управление</h4>'+actions+'</div>'+
    '{!node.is_local&&<div><h4>Связь с агентом</h4>'+link+s.slice(agent,danger)+'</div>}'+
    '{!node.is_local&&<div className="nx-risk"><h4>Требуют подтверждения</h4>'+s.slice(danger,transport)+key+s.slice(remove,end)+'</div>}</div>'+s.slice(end)
  patch("!compact && 'Здоровье'","!compact && 'Проверить связь'")
  patch("!compact && 'Ключ'","!compact && 'Сменить ключ'")
  patch("!compact && 'Перезапуск'","!compact && 'Перезапустить агент'")
  patch("!compact && 'Обновить'","!compact && 'Обновить агент'")
  patch("node.is_local ? 'Имя' : 'Изменить'","node.is_local ? 'Переименовать' : 'Изменить'")
 }
 if(name==='NodeBulkActionsBar'){
  patch('mb-4 rounded-md border bg-muted/30 p-2','nx-batch')
  patch(/Проверить здоровье/g,'Проверить связь')
 }
 if(name==='ProxyNodePanel'){
  patch('space-y-3 rounded-lg border border-amber-500/25 bg-amber-500/5 p-3','nx-proxy')
  patch('DESTINATION обновлён','Адрес назначения обновлён')
  patch("children: 'Все клиенты этого прокси сразу пойдут на новый адрес. Если VPN-сервера там нет, связь пропадёт.'",`children: <span>Маршрут изменится для всех клиентов прокси «{node.name}». Число подключений через него неизвестно. {nodes.find(n=>n.host===trimmed&&n.node_kind!=='proxy')?.status==='online'?'Узел в сети · '+labelFor(trimmed):'Доступность нового назначения не подтверждена. Клиенты могут потерять связь.'}</span>`)
  patch('Прокси (proxy_agent)','Маршрут прокси')
  patch("'proxy.sh обнаружен' : 'proxy.sh не найден'","'Установлен' : 'Не установлен'")
  patch('const showLinkSelect =',`const currentIp=status?.destination_ip??node.destination_ip
  const labelFor=ip=>nodes.find(n=>n.host===ip&&n.node_kind!=='proxy')?.name||'Внешний адрес'
  const changed=!!destination.trim()&&destination.trim()!==currentIp
  const showLinkSelect =`)
  patch('      {showLinkSelect && (',`      <div className="nx-routes">
       <div><small>Сейчас</small><b>{node.name} → {currentIp?labelFor(currentIp):'Не настроено'}</b><code>{currentIp}</code></div>
       {changed&&<div><small>После сохранения</small><b>{node.name} → {labelFor(destination.trim())}</b><code>{destination.trim()}</code></div>}
      </div>
      {showLinkSelect && (`)
  patch('>DESTINATION IP</Label>', '>IP назначения</Label>')
  patch('disabled={saving || loading || savingLink}\n                onClick={askSaveDestination}', 'disabled={!changed || saving || loading || savingLink}\n                onClick={askSaveDestination}')
  patch('Меняет целевой IP в iptables DNAT/SNAT на RU-прокси (не через proxy.sh).','Все подключения через этот прокси пойдут на новый адрес. Привязка для мониторинга сохранится.')
  patch(/\{\(status\?\.destination_ip \|\| node\.destination_ip\) && \([\s\S]*?<\/p>\s*\)\}/,'')
  patch('const current = status?.destination_ip ?? node.destination_ip',String.raw`if(!/^(?:\d{1,3}\.){3}\d{1,3}$/.test(trimmed)||trimmed.split('.').some(v=>Number(v)>255)){
      notifyError('Введите корректный IPv4-адрес');return
    }
    const current = status?.destination_ip ?? node.destination_ip`)
 }
 if(name==='NodeUpdateDialog'){
  patch('className="max-w-lg"','className="nx-update max-w-lg"')
  patch(/<DialogDescription>[\s\S]*?<\/DialogDescription>/,'<DialogDescription>{node?.name} · {node?.host}</DialogDescription>')
  patch(/<div className="rounded-md border bg-muted\/30 p-4 text-sm">[\s\S]*?<GitBlock title="Node agent \(AdminPanelAZ\)" info=\{agentInfo\} \/>/,`<div className="nx-versions">
              <div><small>Установлено</small><b>{agentVersion}</b><code>{agentInfo?.local_hash}</code></div>
              <span>→</span>
              <div><small>Доступно</small><b>{agentInfo?.version||'—'}</b><code>{agentInfo?.remote_hash}</code></div>
            </div>
            {agentInfo?.error&&<SettingsAlert variant="danger">{agentInfo.error}</SettingsAlert>}
            {agentInfo?.diverged&&<GitBlock title="История изменений" info={agentInfo}/>}
            {hasUpdates&&!updating&&!showConfirm&&<p className="text-sm text-muted-foreground">Доступна новая версия агента. Перед установкой потребуется подтверждение.</p>}`)
  patch('const res = await applyNodeUpdate(node.id)', 'await new Promise(resolve=>setTimeout(resolve,750))\n      const res = await applyNodeUpdate(node.id)')
  patch('Обновление узла','Обновление агента')
  patch('label="Обновление узла..."','label="Устанавливаем обновление агента…"')
  patch('Будет выполнен git pull для node agent на узле «{node?.name}». Node agent может перезапуститься —\n                выполните проверку здоровья после завершения.', 'Агент на узле «{node?.name}» может перезапуститься. После обновления проверьте связь. В демо изменения моделируются.')
  patch('Применить','Обновить')
 }
 return s
}