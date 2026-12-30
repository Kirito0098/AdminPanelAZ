module.exports=(name,s)=>{
 if(name==='warper')return s.slice(0,s.indexOf('  return openTicketEventSource'))+`  let closed=false
  const run=async()=>{
   try{
    const {node_id:id}=await getWarperHealth()
    for(const line of ['Демо · проверка версии','Загрузка пакета','Применение обновления']){
     if(closed)return
     onEvent({event:'log',line})
     await new Promise(resolve=>setTimeout(resolve,450))
    }
    if(closed)return
    await apiFetch('/warper/updates/demo',{method:'POST',body:JSON.stringify({id})})
    if(!closed)onEvent({event:'done',success:true,return_code:0})
   }catch(e){if(!closed)onError?.(e.message)}
  }
  run()
  return {close(){closed=true},reconnect(){}}
 }`
 if(name==='NodeSelector')return "import {useConfirmDialog} from '@/hooks/useConfirmDialog'\nimport {ConfirmDialogHost} from '@/components/shared/ConfirmDialog'\n"+s
 .replace('const location = useLocation()', 'const {confirm:askWarp,dialogProps:warpDialog}=useConfirmDialog(); const location = useLocation()')
 .replace('const handleActivate = (id: number, label: string) => {','const handleActivate = (id: number, label: string, allowed=false) => {')
 .replace('    void activate(id)',`    if(!allowed&&location.pathname.startsWith('/protocols/warper')&&document.querySelector('[data-warp-dirty="true"]')){
      askWarp({title:'Сменить узел?',description:'Несохранённые изменения AZ-WARP на узле «'+activeNode?.name+'» будут потеряны. Перейти на узел «'+label+'»?',destructive:true,confirmLabel:'Сбросить и перейти',onConfirm:()=>handleActivate(id,label,true)})
      return
    }
    void activate(id)`)
 .replace('    <Select\n      value={String(activeNode.id)}','    <><ConfirmDialogHost dialogProps={warpDialog}/><Select value={String(activeNode.id)}')
 .replace('    </Select>\n  )\n}', '    </Select></>\n  )\n}')
 if(['WarperPage','DomainsTab','IpRangesTab','MonitoringTab','SettingsTab'].includes(name))s="import {UpdatedStatus,WarpFacts,Lookup,HealthChecks,RangeFacts,Conflict} from 'relay-warp-checks'\n"+s
 if(name==='LogsTab')return s.replace("  const filtered =",`  const [auto,enable]=useState(false)
  const [last,stamp]=useState('')
  useEffect(()=>{
   if(!auto||!health?.installed||loading)return
   const t=setInterval(()=>{if(!document.hidden)void load()},5000)
   return ()=>clearInterval(t)
  },[auto,health?.installed,loading,load,last])
  const filtered =`).replace("apply: (response) => setLines(response.lines ?? []),","apply: (response) => {setLines(response.lines ?? []);stamp(new Date().toLocaleTimeString('ru-RU'))},")
 .replace('      {loading ? (',`      <div className="wp-live"><label><input type="checkbox" checked={auto} onChange={e=>enable(e.target.checked)}/> Обновлять каждые 5 с</label><span>{last&&'Обновлено в '+last}</span></div>
      {loading&&!lines.length ? (`)
 if(name==='DomainsTab')s=s.replace('<StatusPanel title="Встроенные списки"', '<div className="wp-side"><StatusPanel title="Встроенные списки"').replace('</StatusPanel>','</StatusPanel><Lookup dirty={dirty}/></div>')
 if(name==='IpRangesTab')s=s.replace(/          <Button variant="outline"[^\n]*handleExport\(true\)[^]*?handleExport\(false\)[^]*?<\/Button>\s*<\/div>/,'</div><RangeFacts disabled={disabled||busy||saving} apply={handleExport}/>')
 if(name==='MonitoringTab')s=s.replace('<StatusSection ','<UpdatedStatus ').replace('activeNode={activeNode} />','activeNode={activeNode} /><HealthChecks/>')
 if(name==='SettingsTab')s=s.replace('<FieldError message={subnetError} />','<FieldError message={subnetError} /><Conflict draft={subnet}/>')
 if(name==='WarperPage')return s.replace('ov-page space-y-4','ov-page wp-page space-y-4')
  .replace('<div className="ov-page wp-page space-y-4">','<div className="ov-page wp-page space-y-4"><WarpFacts status={status} health={health}>')
 .replace(/<\/div>\s*\)\s*}\s*$/,'</WarpFacts></div>)}')
 .replaceAll('shrink-0 gap-1.5 rounded-none','wp-tab shrink-0 gap-1.5 rounded-none')
 .replace('Монит.','Мониторинг').replace('Настр.','Настройки')
 if(name==='WarperSection')return s.replace('rounded-lg border bg-card/50 p-4','wp-card').replace('mb-4 flex flex-wrap items-start justify-between gap-3','wp-heading').replace('flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary','flex shrink-0 items-center text-primary').replace('mt-1 pl-9','mt-1 pl-6')
 if(name==='MonitoringTab')return s.replace(/<TabsList className="[^"]+">/,'<TabsList className="wp-subnav">').replace('title="Обзор"','title="Состояние узла"').replace(/<div className="my-5 border-t" \/>[^]*?<TrafficTab/,'</WarperSection><WarperSection title="Трафик WARP" icon={Activity}><TrafficTab')
 if(name==='AutoResolveSection')return s.replace('Резолвить сейчас','Получить IP').replace('С принудительной синхронизацией','Получить IP и применить').replace('Авто-резолв</','Обновлять каждый час</').replace('Авто-резолв доменов в IP-маршруты','Обновление IP по доменам').replace(/description="Раз в час домены[^"]+"/,'description="Раз в час AZ-WARP добавляет адреса из списка доменов в блок RESOLVED."')
 if(name==='SettingsTab')return s
 .replace('  const [warpKeys,','  const [group,selectGroup]=useState(0)\n  const [warpKeys,')
 .replace('    <div className="space-y-4">\n      <ConfirmDialogHost',`    <div className="wp-settings" data-warp-dirty={mtuDirty||logLevelDirty||subnetDirty||!!(slaveLink||slaveHost||slavePort!=="8444"||ovpnUser||slaveKey||vlessLink||hy2Link||ovpnPassword)||!!currentMode&&modeDraft!==currentMode}>
      <ConfirmDialogHost`)
 .replace(/      <div className="flex flex-col gap-3 rounded-lg border bg-muted\/20 p-4 sm:flex-row[^]*?      <WarperSection\n/,`      <div className="wp-groupbar"><div className="wp-subnav">{['Режим выхода','Сеть и sing-box','Обслуживание','Обновления'].map((label,i)=><button type="button" aria-pressed={i===group} onClick={()=>selectGroup(i)} key={label}>{label}</button>)}</div>
       <Button variant="outline" size="sm" disabled={busy||updating} onClick={()=>void load()}><RefreshCw size={14}/>Обновить</Button></div>
      <div className="wp-mode"><strong>{formatOutboundMode(currentMode??null)}</strong><span>MTU {savedMtu??'—'}</span><span>Логи · {savedLogLevel??'—'}</span><span>sing-box · {singbox?.active?'работает':singbox?'остановлен':'нет данных'}</span></div>
      <div hidden={group!==0}>
      <WarperSection\n`)
 .replace('description="Выберите способ маршрутизации трафика и настройте параметры. Смена режима атомарная: при ошибке остаются прежние режим и конфиг."','description="При ошибке узел сохранит прежний режим и настройки."')
 .replace(/      <div className="grid gap-4 lg:grid-cols-2">\s*<WarperSection title="Сеть WARP"/,'      </div><div hidden={group!==1} className="wp-pair"><WarperSection title="Сеть WARP"')
 .replace(/      <WarperSection\s+title="Управление sing-box"/,'      <div hidden={group!==2} className="wp-pair"><WarperSection title="Управление sing-box"')
 .replace('      <WarperUpdatesSection','      </div><div hidden={group!==3}><WarperUpdatesSection')
 .replace(/(      <\/div><div hidden=\{group!==3\}>[^]*?\n      \/>)/,'$1</div>')
 if(['DomainsTab','CatalogTab','IpRangesTab'].includes(name)){
  const id=name.replace('Tab','').toLowerCase()
  if(name!=='CatalogTab')s="import {useUnsavedGuard as warpGuard} from '@/hooks/useUnsavedGuard'\n"+s.replace('const dirty = draftText !== savedText','const dirty = draftText !== savedText; warpGuard(dirty)')
  s=s.replace(/Текстовый файл доменов[^]*?по одному домену\./,'Укажите по одному домену на строке. Комментарии начинаются с #.').replace(/CIDR-маршруты через sing-box[^]*?на сервере\./,'Укажите по одному адресу IPv4 или подсети на строке.')
   .replace('grid gap-2 sm:grid-cols-2 lg:grid-cols-3','wp-results')
   .replace('title="Предпросмотр"','title="Предпросмотр" aria-label={"Посмотреть "+item.name}')
   .replace('size="sm"\n                        disabled={disabled || busyName','size="sm" variant="outline"\n                        disabled={disabled || busyName')
  return s.replace('    <div className="space-y-4">', '<div className="wp-layout wp-'+id+'" '+(name==='CatalogTab'?'':'data-warp-dirty={dirty}')+'>')
   .replaceAll('<StatusPanel ','<WarpPanel ').replaceAll('</StatusPanel>','</WarpPanel>')
   .replace('Готовые наборы доменов. Включаются отдельно от пользовательского списка ниже.','Каждый список можно включить независимо от своих доменов.')
   .replace('sm:grid-cols-2 lg:grid-cols-3','sm:grid-cols-2')
   .replace('max-w-lg','max-w-lg max-h-[85dvh] overflow-y-auto')+
   '\nfunction WarpPanel({icon:Icon,title,children}){return <section className="wp-card"><div className="wp-heading"><h3 className="flex items-center gap-2"><Icon size={16} className="text-primary"/>{title}</h3></div>{children}</section>}\n'
 }
 return s
}
