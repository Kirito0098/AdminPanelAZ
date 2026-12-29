// Preserve the panel's queries, permissions, group actions and dialogs.
module.exports=function settings(source){
 function patch(pattern,jsx){
  const next=source.replace(pattern,()=>jsx)
  if(next===source)throw Error('Node settings markup changed: '+pattern)
  source=next
 }
 if(source.includes('function NodeOfflineNotifyCard')){
  patch('<Card className="border-border/70">','<Card className="fs-card fs-telegram">')
  patch('<CardContent className="p-4">','<CardContent className="fs-content">')
  patch(/<div className="space-y-3">\s*<div className="flex flex-wrap items-center justify-between gap-3">[\s\S]*?(?=\n        \)\}\n      <\/CardContent>)/,`<>
            <div className="fs-heading">
              <span className="fs-icon"><Bell size={20}/></span>
              <h2>Уведомления Telegram</h2>
              <span className="fs-status" data-on={active}>{active?'Включены':'Выключены'}</span>
            </div>
            <p className="fs-intro">Бот сообщит, если узел перестанет отвечать.</p>
            <div className="fs-route">
              <span><Unplug size={16}/>Нет связи</span>
              <span className="fs-line"><span>{graceMinutes} мин</span></span>
              <span><Send size={16}/>Telegram</span>
            </div>
            <div className="fs-foot">
              <small>{!botTokenSet?'Укажите токен бота в Telegram.':!notifyGlobalEnabled?'Включите уведомления администратору.':active?'Бот подключён':'Включите оповещения о сбоях.'}</small>
              <Button variant="outline" size="sm" asChild><Link to="/telegram?tab=notify">Настроить <ChevronRight size={15}/></Link></Button>
            </div>
          </>`)
  return "import {Unplug,Send} from 'lucide-react'\n"+source
 }
 patch(/<Card>\s*<CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">[\s\S]*?<CardContent className="space-y-4">/,`<Card className={'fs-card fs-sync'+(groups.length||loading||groupsError?' fs-wide':'')}>
        <div className="fs-content">
          <div className="fs-heading">
            <span className="fs-icon"><GitCompare size={20}/></span>
            <h2>Синхронизация HA</h2>
            <span className="fs-status" data-on={!!groups.length&&!groupsError}>
             {groupsError?'Ошибка':loading?'Загрузка':groups.length?'Групп · '+groups.length:'Нет групп'}
            </span>
          </div>
          <p className="fs-intro">Синхронизируйте конфигурации с резервным узлом.</p>
           {!!groups.length&&!groupsError&&!loading&&<div className="fs-route">
            <span><ServerIcon size={16}/>{groups[0].primary_node_name}</span>
            <span className="fs-line"><span><ArrowLeftRight size={16}/></span></span>
            <span><ServerIcon size={16}/>{groups[0].replica_node_names.join(', ')}</span>
          </div>}
          {!groups.length&&!groupsError&&!loading&&<div className="fs-route">
            <span><ServerIcon size={16}/>Основной</span>
            <span className="fs-line"><span><ArrowLeftRight size={16}/></span></span>
            <span><ServerIcon size={16}/>Резервный</span>
          </div>}
          {onlineNodes.length<2&&<small>Для создания группы нужны два VPN-узла в сети.</small>}
          <div className="fs-foot">
            <DocsLink href={DOCS.nodeSync} label="Инструкция" />
            <Button className="fs-refresh" variant="outline" size="sm" title="Обновить группы" aria-label="Обновить группы" onClick={()=>void load()} disabled={refreshing}>
              {refreshing?<Loader2 size={15} className="animate-spin"/>:<RefreshCw size={15}/>}
            </Button>
            <Button size="sm" onClick={openCreate} disabled={onlineNodes.length<2}><Plus size={16}/>Создать группу</Button>
          </div>
        </div>
      </Card>
        <div className="fs-groups space-y-4">`)
 patch(/groupsError \? null : \(\s*<SettingsAlert variant="info" className="py-3">\s*Нет групп\.[\s\S]*?<\/SettingsAlert>\s*\)/,'null')
 patch(/<\/CardContent>\s*<\/Card>\s*<Dialog open=\{dialogOpen\}/,'</div>\n      <Dialog open={dialogOpen}')
 patch(/if \(result.ready\) \{\s*success\('Проверка: готово к DNS-переключению'\)[\s\S]*?\}\s*await load\(\)/,'await load()')
 const cards=source.match(/<ResponsiveDataView\s+mobile=\{(groups\.map\(\(group\) => \([\s\S]*?\)\))\}\s+desktop=\{[\s\S]*?<\/Table>\s*\}[\s\S]*?\/>/)
 patch(cards[0],cards[1])
 patch(/<Card className="p-4">\s*<div className="font-medium">\{group.name\}<\/div>[\s\S]*?<dl className="mt-3 grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">/,`<Card className="fs-pair">
   <div className="fs-title"><h3>{group.name}</h3><span>{group.sync_mode==='auto'?'Автоматическая синхронизация':'Ручная синхронизация'}</span></div>
   <dl>`)
 patch('className="sm:col-span-2"', 'className="fs-replica"')
 patch('<div className="mt-3">\n        <SyncGroupStatusBlock','<div className="fs-health">\n        <SyncGroupStatusBlock')
 patch('Verify: готово','Проверка пройдена')
 patch('Verify: расхождения','Проверка не пройдена')
 patch('Репликация: OK','Синхронизировано')
 patch('<Badge variant={verify.variant}>{verify.label}</Badge>', '<Badge variant={verify.variant} data-good={group.ready===true}>{verify.label}</Badge>')
 patch('<Badge variant={replication.variant}>{replication.label}</Badge>', '<Badge variant={replication.variant} data-good={group.sync_status==="synced"}>{replication.label}</Badge>')
 return "import {Server as ServerIcon,ArrowLeftRight} from 'lucide-react'\n"+require('./group-wizard.cjs')(source)
}