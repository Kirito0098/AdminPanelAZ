// Relay only. Keep the panel's guards, confirmations and request lifecycle.
module.exports=(name,s)=>{
 if(name==='awg2')return s.replace(/return openTicketEventSource\([^]*?\n\}/,`let i=0
 const steps=[{event:'start',mode:options.mode,argv:[]},{event:'log',line:options.ports?'Демо · порты '+options.ports.join(' / '):'Демо · проверка компонентов'},{event:'log',line:'Демо · интерфейсы AntiZapret и VPN проверены. Сервер не изменён.'},{event:'done',success:true,return_code:0}]
 const timer=setInterval(()=>{onEvent(steps[i++]);if(i===steps.length)clearInterval(timer)},380)
 return {close:()=>clearInterval(timer)}
}`).replace(/return apiFetchResponse\(.*/,`return Promise.resolve(new Response('Relay · AWG 2.0 · Демонстрация экспорта. Данных для восстановления нет.',{headers:{'Content-Disposition':'attachment; filename="awg2-demo.txt"'}}))`)
 if(name==='Awg2Page')return require('fs').readFileSync(__dirname+'/awg-overview.inc','utf8')+'\n'+s
 .replace("useState<Awg2Tab>('obfuscation')","useState('overview')")
 .replace('{ready && <Awg2OverviewCards health={health} status={status} loading={loading} />}','')
 .replace('<TabsTrigger value="obfuscation"', '<TabsTrigger value="overview"><LayoutDashboard size={15}/>Обзор</TabsTrigger><TabsTrigger value="obfuscation"')
 .replace('<TabsContent value="obfuscation"', '<TabsContent value="overview"><AwDesk health={health} status={status} go={setTab}/></TabsContent><TabsContent value="obfuscation"')
 .replace('const [tab,','const [lostId,lose]=useState(null);const lost=lostId===activeNodeId;const [tab,')
 .replace('<AwDesk health={health}', '<AwDesk lost={lost} simulate={v=>lose(v?activeNodeId:null)} health={health}')
 .replace('readonly={haReplicaReadonly}','readonly={haReplicaReadonly||lost||health?.unknown}')
 .replaceAll('<TabsTrigger value=', '<TabsTrigger disabled={lost} value=')
 .replace('setTab(v as Awg2Tab)',"{setTab(v);if(v==='overview')void load()}")
 .replace('<BackupTab />','<BackupTab health={health}/>')
 .replace('className="space-y-6"','className="aw-page space-y-4" key={activeNodeId}')
 .replace(/\{ready && \(\s*<SettingsAlert[^]*?\n      \)\}/,'')
 .replace(/<TabsList className="[^"]+"/,'<TabsList className="aw-tabs"')
 .replace('Бэкап','<span aria-label="Резервная копия"><span className="aw-long">Резервная копия</span><span className="aw-short">Копия</span></span>')
 .replace('<Awg2HelpStub health={health} />',`<Awg2HelpStub health={health} go={setTab}>
 <details className="aw-example"><summary>Демо · как выглядит первая установка</summary>
 <Awg2InstallPrompt health={{...health,installed:false,example:true}} activeNode={activeNode} readonly={haReplicaReadonly} onInstalled={()=>void load()} /></details></Awg2HelpStub>`)
 if(name==='Awg2Hero')return s.replace(/<PageSectionHeader[^]*?actions=\{\s*<>/,`<header className="az-head">
 <div><div className="flex items-center gap-3"><h1>AWG 2.0</h1><Badge variant={status.variant}>{status.label}</Badge></div>
 <p className="text-sm text-muted-foreground"><a className="text-primary" href="https://github.com/blindtechnique/az-awg2" target="_blank" rel="noreferrer">az-awg2 ↗</a> · {health?.group ? health.group.group_name+' · '+(readonly?'реплика':'основной узел')+' · ':''}{activeNode?.name}</p></div>
 <div className="az-tools"><a href={DOCS.awg2} target="_blank" rel="noreferrer">Инструкция</a>`).replace(/<\/>\s*\}\s*\/>/,'</div></header>').replace('Обновить данные','Проверить статус')

 const panels="import {Profile,Copies,Changes,Guide} from '../../../demo/relay/AwgPanels';\n"
 if(name==='ObfuscationTab'){
  const alerts=s.slice(s.indexOf('      {reimportAlert'),s.indexOf('      <Card>',s.indexOf('      {reimportAlert')))
  return panels+s.slice(0,s.indexOf('      {CHANGE_CLOSED'))+alerts+
   '<Profile profile={profile} preview={preview} created={profile?.generated?formatDateTime(profile.generated):null} reload={()=>void load()} busy={busy||loading}/></div>)}'
 }
 if(name==='RoutesTab'){
  s=s.replace(/Панель перезапишет строку[^]*?не затрагиваются\./,'На узле «{health?.node_name}» изменятся маршруты в {changed} из {summary?.total ?? 0} профилей AntiZapret. Ключи и IP сохранятся. После обновления передайте владельцам новые профили.')
  const alerts=s.slice(s.indexOf('      {haErrors.length'),s.indexOf('      {appliedSummary &&'))
  return panels+s.slice(0,s.indexOf('      <Card>'))
   .replace('const [result,','const [send,setSend]=useState(health?.reissue??[]);const [result,')
   .replace('setAppliedSummary(data.summary)','setSend(data.clients.filter(x=>x.changed&&!x.error).map(x=>x.name));setAppliedSummary(data.summary)')
   +alerts+'<Changes result={result} applied={appliedSummary} send={send} busy={loading||busy} readonly={readonly} refresh={()=>void runRefresh(true)} apply={askRefresh} error={loadError}/><ConfirmDialogHost dialogProps={dialogProps}/></div>)}'
 }
 if(name==='BackupTab')return panels+s.slice(0,s.indexOf('  return (\n    <div'))
  .replace('function BackupTab()', 'function BackupTab({health})')
  .replace('Бэкап AWG 2.0 скачан','Пример скачан')+
  '  return <Copies health={health} busy={downloading} download={()=>void handleDownload()}/>}'
 if(name==='Awg2HelpStub')return panels+s.slice(0,s.indexOf('  return ('))
  .replace('Awg2HelpStub({ health }','Awg2HelpStub({ health,go,children }')+
  '  return <Guide example={children} go={go} install={health?.install_command||AWG2_INSTALL_CMD} update={updateCmd}/>}'
 if(name==='Awg2InstallPrompt')return s.slice(0,s.indexOf('  return ('))+
  '  return <section className="aw-install"><strong><Server size={16}/>AWG 2.0 не установлен</strong><p>Узел · {nodeLabel}. Для установки нужна работающая база AntiZapret.</p>'+
  '<div className="aw-buttons"><Awg2InstallDialog mode="install" triggerLabel="Установить из панели" disabled={readonly} onCompleted={onInstalled}/><Button asChild size="sm" variant="outline"><Link to="/nodes">К узлам</Link></Button></div>'+
  '{!health?.example&&<details><summary>Установка через SSH</summary><pre>{installCmd}</pre></details>}</section>}'
 if(name==='Awg2InstallDialog')return "import {useNode as useAwNode} from '@/context/NodeContext';\n"+s
 .replace('Панель запускает обновление слоя на активном узле и показывает live-лог выполнения.','После обновления панель проверит оба интерфейса.')
 .replace(/onClick=\{\(\) => \{\s*if \(running\) closeStream\(\)\s*setRunning\(false\)\s*setOpen\(false\)\s*\}\}/,'onClick={()=>handleOpenChange(false)}')
 .replace(/<SettingsAlert variant="warning" title="Только через SSH">[^]*?<\/SettingsAlert>/,'{mode==="install"&&<p className="aw-ssh">Базовую установку AntiZapret и перезагрузку выполняйте через SSH.</p>}')
 .replace('<DialogFooter>','<DialogFooter className="aw-foot">')
 .replace('min-h-48 max-h-80','aw-log')
 .replace('Поток молчит','Нет событий от узла')
 .replace('Лог выполнения','Журнал операции')
 .replace('Лог появится после запуска операции.','Здесь появится ход операции.')
 .replace('Установка завершена успешно.','Демо · установка завершена.')
 .replace('Обновление завершено успешно.','Демо · обновление завершено.')
 .replace('const streamRef =', 'const {activeNode:awNode}=useAwNode();const [ports,choose]=useState(["",""]);const custom=ports.some(Boolean);const invalid=mode==="install"&&custom&&(+ports[0]===+ports[1]||ports.some(p=>(!Number.isInteger(+p)||+p<1024||+p>65535)));const streamRef =')
 .replace('    closeStream()\n    setLastError(null)', '    if(invalid)return;closeStream()\n    setLastError(null)')
 .replace('            template,','            template,ports:custom?ports:null,')
 .replace('if (event.success) {','if (event.success) {if(mode==="update"){(window.awUpdated??={})[awNode.id]=true;window.dispatchEvent(new Event("aw-updated"))}')
 .replace('disabled={running} onClick={handleStart}', 'disabled={running||invalid} onClick={handleStart}')
 .replace('          <div className="space-y-4">','          <div className="space-y-4">{mode==="install"?<fieldset className="aw-ports"><legend>UDP-порты · автоматически, если оба поля пусты</legend>{["AntiZapret","VPN"].map((label,i)=><label key={label}>{label}<input type="number" placeholder="Авто" value={ports[i]} disabled={running} onChange={e=>choose(ports.map((p,j)=>j===i?e.target.value:p))}/></label>)}{invalid&&<p role="alert">Укажите два разных порта от 1024 до 65535.</p>}</fieldset>:<div className="aw-pre"><strong>{awNode?.name} · только этот узел</strong><span>Профили и порты сохранятся. Реплики обновляются отдельно.</span><span>Копия панели с AWG · вчера, 03:15</span><span>{window.awUpdated?.[awNode?.id]?"Сборка от 29.12 · повторная установка":"Сборка от 21.12 → 29.12 · демо"}</span></div>}')
 .replace('Панель запускает upstream install.sh на активном узле и показывает live-лог выполнения.', 'Установка и обновление используют скрипт проекта az-awg2. Ход операции появится в журнале.').replace(/<DialogContent /,'<DialogContent data-aw-dialog="" ').replace('<DialogHeader>','<DialogHeader><span className="text-xs text-primary">Демо · команды на сервере не выполняются</span>')
 return s
}
