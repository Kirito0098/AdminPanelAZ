// Relay only. Retain the page's guarded requests, diff logic, role checks and confirmations.
module.exports=(name,s)=>{
 if(name==='TransferFilesDialog')return "import {TransferSummary} from '../../../demo/relay/FileDesk';\n"+s
 .replace(/<div className="flex items-center gap-3 rounded-lg border bg-muted\/30 p-3">[^]*?(?=<section className="space-y-3">)/,'<div className="fe-from"><Server size={16}/> <span>Источник</span><strong>{sourceNode?.name}</strong></div>')
 .replace(/<div className="space-y-4">\s*<SettingsAlert variant=\{result.success[^]*?(?=\n      \)\}\n    <\/AppDialog>)/,'<TransferSummary result={result}/>')
 .replace('  sourceNode,','  sourceNode,sourceLabel,')
 .replace('{sourceNode?.name}</strong>', '{sourceLabel}</strong>')
 .replace('<TransferSummary result={result}/>','<TransferSummary result={result} sourceLabel={sourceLabel}/>')
 .replace('const handleClose =','useEffect(()=>{if(!open)simulate(false)},[open])\n const handleClose =')
 .replace('const [allOnline,','const [partial,simulate]=useState(false)\n  const [allOnline,')
 .replace('setTransferAllFiles(true)','setTransferAllFiles(!activeFileKey)')
 .replace('const targetCount =','const dnsOnly=selectedFileKeys.length>0&&selectedFileKeys.every(k=>k.startsWith("kresd_custom"))\n const targetCount =')
 .replace('        runDoall,','        runDoall:runDoall&&!dnsOnly,')
 .replace('<SectionTitle step={3} title="После записи" />','<SectionTitle step={3} title="После записи" />{dnsOnly?<p className="text-sm text-muted-foreground">Для DNS-политик обновление маршрутов VPN не требуется.</p>:<>')
 .replace('          </section>\n\n          {!canSubmit','          </>}</section>\n\n          {!canSubmit')
 .replace('node.id !== sourceNode?.id','node.node_kind!=="proxy" && node.id !== sourceNode?.id')
 .replace('fileKeys: selectedFileKeys,','demoPartial: partial&&targetCount>1,fileKeys: selectedFileKeys,')
 .replace('className="max-w-xl"','className="fe-transfer max-w-2xl"')
 .replace('конфигурационных файлов с узла','файлов с узла, включая скрытые')
 .replace('Перенести файлы на другие узлы','Копирование файлов')
 .replace('<SectionTitle step={3}',`{targetCount>1&&<label className="fe-sim"><input type="checkbox" checked={partial} onChange={e=>simulate(e.target.checked)}/>Демо · показать отказ последнего узла</label>}
 <SectionTitle step={3}`)
 .replace('Копирование конфигурации AntiZapret. Исходный узел не изменяется.','На выбранных VPN-узлах файлы будут заменены. Исходный узел не изменится.')
 .replace('Перенести ·','Копировать ·').replace("'Перенести'","'Копировать'")
 .replace('Что переносим','Файлы').replace('Куда переносим','Узлы назначения')

 function part(a,b,value){
  const i=s.indexOf(a),j=s.indexOf(b,i+1)
  if(i<0||j<0)throw Error('Missing editor section '+a)
  s=s.slice(0,i)+value+s.slice(j)
 }
 part('<PageSectionHeader','{showTransferButton ? (',`<header className="fe-heading"><div><h1>Редактор файлов</h1>{activeNodeHa?<span className="fe-ha" title={fileTarget}><Layers size={14}/>{scopeLabel}</span>:<NodeBadge name={activeNode?.name} status={activeNode?.status}/>}</div>
 <div><Button size="sm" variant="outline" aria-expanded={helpOpen} onClick={()=>setHelpOpen(!helpOpen)}><HelpCircle size={15}/>Справка</Button>
 `)
 part('          </>\n        }\n      />\n\n      <SettingsCollapsible','<ol className=',`</div></header>
 {helpOpen&&<section className="fe-help"><a href={DOCS.editFiles} target="_blank" rel="noreferrer">Инструкция ↗</a>
 `)
 part('<div className="grid grid-cols-1 gap-3 lg:grid-cols-[240px','{staleDraftNodeId != null ?',`<div className="fe-grid">
 <FileList key={user?.id} userId={user?.id} files={files} meta={getFileMeta} labels={GROUP_LABELS} active={activeKey} dirty={hasUnsavedChanges} select={selectFile}/>
 <Card className="fe-main"><div className="fe-title">
 <div><ActiveIcon size={17}/><h2>{active?.title}</h2><code>{active?.filename}</code>
 {hasUnsavedChanges?<em>Есть правки</em>:pendingApply&&!activeIsKresd?<em>Не применено</em>:null}</div>
 <p>{activeMeta?.description}</p>
 `)
 part('<div className="flex flex-wrap gap-1.5 text-xs">','{fileLoading ? (',`<CardContent className="fe-body">
 `)
 part('<Textarea\n','\n              )}',`<TextDesk key={activeNodeId+':'+activeKey} value={content} onChange={setContent} title={active?.title} placeholder={activeMeta?.placeholder}
 readOnly={nodeReadonly||!isAdmin||saving||!editorInSync} stats={stats.lines+' '+pluralRu(stats.lines,['строка','строки','строк'])+' · '+formatBytes(stats.bytes)}
 save={()=>{if(hasUnsavedChanges){if(activeIsKresd)setConfirmApply(true);else void handleSaveOnly()}}}/>`)
 return "import {Layers} from 'lucide-react';import {FileList,TextDesk,readHidden} from '../../demo/relay/FileDesk';\n"+s
 .replace('<div className="space-y-4">\n      <ConfirmDialogHost','<div className="fe-page">\n      <ConfirmDialogHost')
 .replace('  const showTransferButton =',`  const groupLabel=activeNodeHa?.group_name?.trim()||String(activeNodeHa?.sync_group_id??'')
  const scopeLabel=/^HA(?:$|[^a-z0-9])/i.test(groupLabel)?groupLabel:'HA · '+groupLabel
  const serverLabel=activeNode?.name??'не выбран'
  const fileTarget=activeNodeHa?scopeLabel+' · '+(isHaReplica?'реплика':'основной узел')+' «'+serverLabel+'»':serverLabel
  const showTransferButton =`)
 .replace('sourceNode={activeNode}', 'sourceNode={activeNode} sourceLabel={fileTarget}')
 .replaceAll("на сервер{' '}","на{' '}")
 .replaceAll("<strong>{activeNode?.name ?? 'активный'}</strong>", "<strong>{activeNodeHa?'основной узел «'+serverLabel+'» группы «'+groupLabel+'»':'узел «'+serverLabel+'»'}</strong>")
 .replace("Работа идёт на сервере «{activeNode?.name ?? 'не выбран'}».","{fileTarget}.")
 .replaceAll("{isHaAutoPrimary ? '; на резерв уйдёт автоматически' : ''}", "{isHaAutoPrimary ? '. Синхронизация HA включена' : activeNodeHa?.sync_mode==='manual_full'?'. Синхронизация HA вручную':''}")
 .replace('return validParam ?? list[0]?.key ?? null','const excluded=readHidden(user?.id);return validParam ?? list.find(f=>!excluded.includes(f.key))?.key ?? list[0]?.key ?? null')
 .replace('[doneGlobal, listRequests, notifyError, searchParams, startGlobal]', '[doneGlobal, listRequests, notifyError, searchParams, startGlobal,user?.id]')
 .replace('</SettingsCollapsible>','</section>}')
 .replaceAll('На другие серверы','Копировать на узлы')
 .replace('className="space-y-2" aria-live="polite"','className="fe-compare" aria-live="polite"')
 .replace('className="flex flex-col gap-2 border-t pt-3 sm:flex-row sm:items-center sm:justify-between"','className="fe-save"')
 .replace('content_overrides: options.contentOverrides,','content_overrides: options.contentOverrides,demo_partial:options.demoPartial,')
 .replace('disabled={nodeReadonly || transferLoading || files.length === 0}','disabled={nodeReadonly||transferLoading||!editorInSync||saving}')
 .replace('const PENDING_APPLY_KEY = \'adminpanelaz_edit_files_pending_apply\'',"const PENDING_APPLY_KEY = 'relay_editor_pending'")
 .replace("const PENDING_APPLY_KEY =", "const fileFlags=new Map();const PENDING_APPLY_KEY =")
 .replaceAll("localStorage.setItem(", "fileFlags.set(").replaceAll("localStorage.getItem(", "fileFlags.get(")
 .replace('<ol className="space-y-2 text-sm text-muted-foreground">','{activeMeta?.hint&&<p>{active?.title} · {activeMeta.hint}</p>}<p>Ctrl+F — найти в файле. Enter или F3 — следующее совпадение. Ctrl+S — сохранить список без применения или открыть подтверждение для DNS.</p><ol className="space-y-2 text-sm text-muted-foreground">')
 .replace("setSavedContent(saveContent)","setSavedContent(saveContent);setDiffOpen(false)")

 .replace('С сервером\n','Сравнить с сервером\n')
 .replace('Сохранить</strong> — на диск без VPN.', 'Сохранить</strong> — записать файл.')
 .replace('Применить</strong> — ещё и маршруты','Применить</strong> — обновить маршруты VPN')
}
