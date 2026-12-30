// Standalone Relay only. Use the existing active-node API and reset all open forms on node change.
module.exports=(name,s)=>{
 if(name==='NodeSelector')return s
 .replace('!isNodeHaReplica(node.id, syncGroups)',"(location.pathname.replace(/\\/$/,'')==='/protocols/warper'||!isNodeHaReplica(node.id, syncGroups))")
 .replace('{node.is_local && (',"{location.pathname.startsWith('/protocols/warper')&&isNodeHaReplica(node.id,syncGroups)&&<Badge variant=\"outline\">Реплика</Badge>}{node.is_local && (")
 if(name==='OverviewCards')return s.slice(0,s.indexOf('  if (loading && !health)'))+`  return <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-muted-foreground">
   {cards.slice(1).map(({key,title,icon:Icon,value})=><button type="button" className="flex items-center gap-1.5 hover:text-primary" key={title} onClick={()=>onNavigate?.(key)}>
   <Icon size={14}/>{title}<strong className="text-foreground">{value}</strong></button>)}
   <span>Трафик за сегодня</span>
  </div>
 }`
 if(name==='WarperHero')return s.replace(/    <PageSectionHeader[^]*?\n    \/>/,`    <div className="az-head">
     <div><div className="flex items-center gap-3"><h1>AZ-WARP</h1>{health&&!loading&&<Badge variant={status.variant}>{status.label}</Badge>}</div>
      <p className="ov-intro">{nodeLabel} {health?.version&&' · v'+health.version}</p>
     </div>
     <div className="az-tools"><a href={DOCS.warper} target="_blank" rel="noreferrer">Инструкция</a>
      <Button variant="outline" aria-label="Обновить данные" title="Обновить данные" onClick={onRefresh} disabled={loading||toggling}><RefreshCw size={16} className={loading?'animate-spin':''}/></Button>
      {health?.installed&&<Button variant={health.active?'outline':'default'} disabled={loading||toggling||!canToggle} onClick={handleClick}><Power size={15}/>{warperToggleLabel(health)}</Button>}
     </div>
    </div>`)
 if(name==='WarperInstallPrompt')return s.slice(0,s.indexOf('  return ('))+`  return <section className="ov-card"><header><CloudOff/><h2>AZ-WARP на этом узле не установлен</h2></header>
   <div className="ov-pad"><p>Если для узла «{activeNode?.name}» отдельная маршрутизация не нужна, оставьте всё как есть. Другие серверы продолжат работать со своими настройками.</p>
   <details><summary>Как установить модуль на выбранном сервере</summary>
   <p>Команда для терминала узла «{activeNode?.name}». В демо установка не выполняется.</p>
   <pre className="whitespace-pre-wrap break-all rounded-lg bg-muted p-3 text-xs">{INSTALL_CMD}</pre></details></div>
   <footer><Button variant="outline" asChild><Link to="/nodes">Перейти к узлам</Link></Button></footer></section>
 }`
 return s.replace('export default function WarperPage() {',`export default function WarperPage(){
   const {activeNode}=useNode()
   return <WarpNode key={activeNode?.id}/>
 }
 function WarpNode(){`)
 .replace('const onReplica = useHaReplicaReadonly()', 'const {activeNodeHa:ha}=useNode()')
 .replace(/<div className="space-y-5">\s*\{onReplica[^]*?<WarperHero/, '<div className="ov-page space-y-4"><WarperHero')
 .replace('<WarperAlerts',`<div className="flex flex-wrap gap-x-3 gap-y-1 border-b pb-3 text-sm">
 <strong>{ha?ha.group_name+' · '+(ha.role==='primary'?'Основной':'Реплика'):'Отдельный узел'}</strong>
 <span className="text-muted-foreground">Изменения действуют только на узле «{activeNode?.name}». {ha&&'Участники HA настраиваются независимо.'}</span>
 </div>
 {health&&!health.installed?null:<WarperAlerts`).replace(/(<WarperAlerts[^]*?\/>)/,'$1}')
 .replace(/<TabsList className="[^"]+">/,'<TabsList className="flex h-auto w-full flex-wrap justify-start gap-1 border-b bg-transparent p-0">')
 .replaceAll('shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm','shrink-0 gap-1.5 rounded-none border-b-2 border-transparent py-3 px-2 data-[state=active]:border-primary data-[state=active]:text-primary data-[state=active]:bg-transparent data-[state=active]:shadow-none')
}
