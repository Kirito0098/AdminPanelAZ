// Standalone prototype only. The production scheduler still uses server ingestion.
module.exports=function githubSource(name,s){
 if(name==='CidrScheduleCard'){
  s="import {SnapshotStatus} from 'relay-snapshot'\nimport {GitBranch as Github} from 'lucide-react'\n"+s
  return s.replace('schedule.enabled !== draft.enabled ||','schedule.notify !== draft.notify || schedule.retry !== draft.retry || schedule.enabled !== draft.enabled ||')
   .replace('enabled: draft.enabled,','enabled: draft.enabled, retry: draft.retry, notify: draft.notify,')
   .replace('Расписание загрузки списков','Обновление базы провайдеров')
   .replace('Панель обновит базу провайдеров на контроллере. Сборку и отправку на узлы вы запускаете отдельно.','Расписание действует для контроллера. В демо запуск по времени не выполняется.')
   .replace('<div className="rt-plan">',`<div className="rt-settings-grid"><div className="rt-settings-fields"><div className="rt-plan">`)
   .replace('Только ручная загрузка','По запросу с GitHub')
   .replace('Включить автообновление','Скачивать базу по расписанию')
   .replace('Загружать свежие данные по расписанию','Обновятся все провайдеры. На узлы отправляются только изменённые файлы.')
   .replace('Время указано по UTC','{draft.refresh_time <= "03:37" ? "К этому времени новая база обычно ещё не готова." : "Время указано по UTC"}')
   .replace('<div className="flex flex-wrap items-center justify-between gap-3 border-t',`{draft.enabled&&<div className="rt-retry">
    <div><Label htmlFor="rt-retry">Повторить через час при ошибке</Label><p>Панель повторит загрузку с GitHub один раз.</p></div>
    <Switch id="rt-retry" checked={Boolean(draft.retry)} onCheckedChange={retry=>patchDraft({retry})}/>
   </div>}
   <div className="rt-retry"><div><Label htmlFor="rt-notify">Уведомлять об ошибках проверки GitHub</Label><p>Причина ошибки останется в «Обновлении», даже если отключить уведомления.</p></div><Switch id="rt-notify" checked={Boolean(draft.notify)} onCheckedChange={notify=>patchDraft({notify})}/></div>
   </div><section className="rt-source">
    <div><Github size={19}/><strong>Готовая база с GitHub</strong><small>Основной способ</small></div>
    <SnapshotStatus/>
    <p>Сборка начинается ежедневно в 03:37 UTC. Запланируйте загрузку с запасом на её завершение.</p>
    <p>При сбое сохранится прежняя база. Ручной сбор на сервере доступен во вкладке «Обновление».</p>
   </section></div>
   <div className="flex flex-wrap items-center justify-between gap-3 border-t`)
 }
 if(name!=='CidrPipelineTab')return s
 const selected=s.indexOf('<ProviderFileSelection'),after=s.indexOf('{snapshot && (',selected)
 const cut=(start,end)=>s.slice(s.indexOf(start,selected),s.indexOf(end,s.indexOf(start,selected)))
 const action=(key)=>{
  const at=s.indexOf(key,selected)
  if(at<0)throw Error('Missing routing action '+key)
  return s.slice(s.lastIndexOf('<Button',at),s.indexOf('</Button>',at)+9)
 }
 if(selected<0||after<0)throw Error('Missing provider selection')
 const picker=cut('<ProviderFileSelection','<div className="space-y-4 mb-6').replace('showQuickIngest={Boolean(onRefreshOne)}','showQuickIngest={reserve && Boolean(onRefreshOne)}')
 const retry=cut('{failedProviderCount > 0 && (','<Button size="sm" disabled={refreshDisabled}')
 const controls=`<section className="rt-source rt-git">
  <div><Github size={19}/><strong>Готовая база с GitHub</strong><small>Основной способ</small></div>
  <p id="cidr-snapshot-hint">Скачивается вся база. Ваши сети, ASN и более свежие локальные записи сохранятся.</p>
  <SnapshotStatus metadata={cidrDb?.snapshot_info} disabled={pipelineBusy||readonly} download={()=>setConfirmSnapshot(true)}/>
 </section>
 <details className="rt-reserve" onToggle={e=>setReserve(e.currentTarget.open)}>
  <summary>Резервный способ · собрать на сервере</summary>
  <p>Если GitHub недоступен, сервер сам опросит источники для отмеченных ниже провайдеров. Это дольше и создаёт нагрузку на сервер.</p>
  <div>${retry}${action('onClick={onRefreshDb}')}</div>
 </details>
 ${picker}
 <div className="space-y-4 mb-6 mt-4">
  <div className="rounded-lg border p-4">
   <div className="rt-source-tools">${action('onClick={onOpenCustomWizard}')}${action('onClick={() => setConfirmClear(true)}')}</div>
 `
 s=s.slice(0,selected)+controls+s.slice(after)
 return "import {SnapshotStatus} from 'relay-snapshot'\nimport {GitBranch as Github} from 'lucide-react'\n"+s
  .replace('const [confirmSnapshot','const [reserve,setReserve]=useState(false)\n  const [confirmSnapshot')
  .replace('Выберите списки для обновления. Можно загрузить один список или сразу несколько.','Сначала обновите базу. Затем выберите провайдеров для подготовки файлов и отправки на узлы.')
  .replace('Обновить из интернета','Собрать на сервере')
  .replace('Обновить выбранные','Собрать на сервере')
  .replace('disabled={deployDisabled || pipelineBusy} onClick={onDeploy}', 'disabled={deployDisabled || pipelineBusy || deployPreview?.has_changes===false} onClick={onDeploy}')
  .replace('Кто запустил','Источник')
  .replace('{item.shortLabel}', '{item.stage===2?"Файлы":item.shortLabel}')
  .replace('{buildStage.label}', 'Подготовка файлов')
  .replace('Загрузка и сборка меняют только данные контроллера. На выбранные узлы файлы попадут при развёртывании.', 'Файлы попадут на выбранные узлы только на третьем этапе.')
  .replace('Собрать списки','Подготовить файлы')
  .replace('Собрать (','Подготовить (')
  .replace('Панель соберёт файлы для выбранных провайдеров','Контроллер подготовит файлы из базы без повторного опроса провайдеров')
  .replace('Замена пулов провайдеров','Обновление базы')
  .replace('Текущие пулы провайдеров в SQLite будут заменены данными из последнего снимка на GitHub. При частичной загрузке часть провайдеров останется на прежних данных.','Если для части провайдеров нет новых данных, их прежние записи сохранятся. В демо загрузка имитируется.')
  .replace(/description="Снимок с GitHub[^"]+"/,'description="Обновятся все провайдеры независимо от отметок в списке. Свои сети и более свежие записи сохранятся. Файлы на узлах останутся без изменений."')
}
