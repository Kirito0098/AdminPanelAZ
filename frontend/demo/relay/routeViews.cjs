// Scoped to the standalone demo. Keep original state, actions and permissions.
module.exports=function refine(name,s){
 const change=(from,to)=>{
  const updated=s.replace(from,to)
  if(s===updated)throw Error('Relay routing: check '+name+' '+from)
  s=updated
 }
 if(name==='RoutingPage')change('<ProvidersTab','<ProvidersTab refreshAfterSave={()=>load({manual:true})}')
 if(name==='ProvidersTab'){
  change('export default function ProvidersTab({','export default function ProvidersTab({refreshAfterSave,')
  change('<ProviderEditorDialog','<ProviderEditorDialog refreshAfterSave={refreshAfterSave}')
 }
 if(name==='ProviderEditorDialog'){
  change('export default function ProviderEditorDialog({','export default function ProviderEditorDialog({refreshAfterSave,')
  change('setCidrCount(result.cidr_count)','setCidrCount(result.cidr_count);void refreshAfterSave()')
 }
 if(name==='CidrScheduleCard')change('каждую ночь','Каждый день')
 if(name==='DeployPreviewPanel'){
  change('<Table>','<details className="rt-files"><summary>Файлы · {node.files?.length??0} <span>Изменятся · {node.files?.filter(f=>f.diff?.changed).length??0}</span></summary><Table>')
  change('</Table>','</Table></details>')
 }
 if(name==='RuntimeBackupsPanel'){
  change(/Копии создаются автоматически[\s\S]*?разворачивает их на узлы\./,'В демо копия сохраняется перед отправкой. Для восстановления выберите те же узлы и списки, что и при отправке.')
  change('className="mt-3 rounded-md border overflow-hidden"','className="rt-backups mt-3 rounded-md border overflow-hidden"')
 }
 if(name==='CidrPipelineTab'){
  change('pipelineBusy={pipelineBusy || readonly || selectedProviderFiles.length === 0}', 'pipelineBusy={deployDisabled}')
  change('Формирование AP-*-include-ips.txt из локальной БД. Используется выбор провайдеров с этапа 1 (','Панель соберёт файлы для выбранных провайдеров (')
  change('mb-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4 text-sm','rt-last mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4 text-sm')
 }
 if(name==='ConfirmActionDialog'){
  change('Файлы на контроллере будут восстановлены из выбранной резервной копии и отправлены на узлы. Операция идёт в фоне.','На выбранных узлах файлы будут заменены копией. Для изменения действующих маршрутов потребуется отдельное применение.')
  change('Списки AP-*-include-ips.txt будут сгенерированы на контроллере из локальной SQLite БД. Файлы на узел не отправляются.','Панель подготовит файлы из базы провайдеров. На узлах ничего не изменится.')
  change('Ранее собранные файлы с контроллера будут отправлены на узлы и синхронизированы с AntiZapret. Узлы не в сети будут пропущены. Правила маршрутизации не применяются — это делается после включения провайдеров.','Панель заменит файлы на выбранных узлах. Действующие маршруты изменятся только после применения.')
 }
 if(name==='RoutingPage')change('<AnalysisTab providers=', '<AnalysisTab controls={{toggle:toggleProvider,apply:applyRouting,node:activeNode?.name||data.node_name,readonly,locked:readonly||pipelineBusy||actionLoading||refreshing}} providers=')
 if(name==='AnalysisTab'){
  change('function AnalysisTab({ providers, onNavigateTab }','function AnalysisTab({ providers, onNavigateTab, controls }')
  const sample=require('fs').readFileSync(require('path').join(__dirname,'dpi-example.txt'),'utf8').replace(/^\uFEFF/,'').trim()
  s='import {DpiReport} from "relay-dpi"\nconst sampleLog='+JSON.stringify(sample)+'\n'+s
  change(/<StatusPanel title="Анализ лога DPI checker"[\s\S]*?<\/StatusPanel>/,'<p className="rt-hint">Строки alived показывают доступность, tcp 16-20 — результат проверки. События с одним ID объединяются. При повторе используется последнее значение каждого типа. Если в журнале несколько запусков, вставляйте их по одному.</p>')
  change('variant={confidence.variant}', 'variant={item.level==="skip"?"outline":confidence.variant}')
  change('Надёжных рекомендаций','Рекомендации')
  change('высокая/средняя уверенность, обязательно или рекомендуется','можно включить')
  change('Слабых сигналов','Под вопросом')
  change('слабый или неоднозначный сигнал','мало данных')
  change('label="Можно не включать"','label="Без замечаний"')
  change('не обнаружено на узлах','изменений не нужно')
  change('setResult(response)','setResult(response); if(response.success) requestAnimationFrame(()=>document.querySelector(".dpi-report, .rt-metrics")?.scrollIntoView({block:"start"}))')
  change('<div className="space-y-6">\n      <details','<div className="space-y-5 rt-analysis">\n      <div className="rt-lab"><details')
  change('Формат лога и обозначения DPI checker','Как читать исходный лог')
  change('<div className="rounded-xl border bg-card p-4 space-y-3">','<div className="rt-log rounded-xl border bg-card p-4 space-y-3">')
  change('Лог проверки</div>','Результаты проверки DPI</div>')
  change('Консоль проверки, таблица 6 колонок или 4 колонки (ID · провайдер · доступность · DPI)','Вставьте вывод консоли DPI checker целиком, включая строки alived и tcp 16-20.')
  change('Открыть checker','Открыть DPI checker')
  change(/placeholder=\{.Пример:[\s\S]*?\}\n          className/, 'aria-label="Результаты проверки DPI" placeholder="[08:52:40.491] DPI checking(#CA.CF-01)/INFO: alived: unknown…" className')
  change('onChange={(event) => setLogText(event.target.value)}','onChange={(event) => {setLogText(event.target.value);setResult(null);setError(null)}}')
  change('Вставьте лог с результатами проверки tcp 16-20','Введите данные или вставьте пример.')
  change('<span className="ml-1.5">Анализировать','<span className="ml-1.5">Разобрать')
  change('{result?.success && (',`<aside className="rt-aside">
   <h3>Пример отчёта</h3>
   <p>Отчёт за 08:52:40–08:52:57. Результаты можно отфильтровать по статусу.</p>
   <ul><li>Узлы <b>36</b></li><li>С результатом TCP <b>19</b></li><li>Без ответа <b>17</b></li></ul>
   <Button variant="outline" type="button" disabled={loading} onClick={()=>{setResult(null);setError(null);setLogText(sampleLog)}}>Вставить пример</Button>
   <p>Журнал разбирается в браузере. Запросов к узлам нет.</p>
  </aside></div>
  {result?.console_report && <DpiReport controls={controls} result={result} providers={providers} onNavigateTab={onNavigateTab}/>}
  {result?.success && !result.console_report && (`)
  change('grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4','rt-metrics grid grid-cols-2 gap-3 lg:grid-cols-4')
  change('Рекомендации по CIDR-спискам','Результаты по провайдерам')
  change('Полная расшифровка: ID checker → hostname → результат tcp 16-20','Узел, имя хоста и результат проверки')
 }
 if(name==='ProvidersTab'){
  change('title="CIDR-провайдеры"','title="Списки провайдеров"')
  change('flex flex-col gap-2 rounded-lg border px-3 py-2.5 transition-colors','rt-provider flex flex-col gap-2 rounded-lg border transition-colors')
  change('border-emerald-500/35 bg-emerald-500/[0.06]','rt-enabled')
  change('border-border/70 bg-muted/15 opacity-85','bg-card')
  change("className={p.enabled ? 'bg-emerald-600' : undefined}",'className="shrink-0"')
  change("label: 'БД'","label: 'В базе'")
  change("label: 'Контр.'","label: 'Собрано'")
  change("label: 'Узел'","label: 'На узле'")
  change(/<p className="text-\[11px\] text-muted-foreground">\s+CIDR:[\s\S]*?<\/p>/,'<p className="rt-hint">Указано количество сетей в базе, в собранном файле и на узле. Переключатель меняет список для следующего применения.</p>')
  change('grid gap-2 sm:grid-cols-2 xl:grid-cols-3','rt-catalog')
  change('<Pencil size={13} />','<Pencil size={15} />')
  change('<span>{formatDt(dbMeta?.last_refreshed_at)}</span>','<span>Обновлено {formatDt(dbMeta?.last_refreshed_at)}</span>')
 }
 if(name==='CidrScheduleCard'){
  change('Автообновление CIDR\n        </CardTitle>\n        <CardDescription>\n          Когда и как часто панель сама загружает базу провайдеров. Время — UTC.', 'Расписание загрузки списков\n        </CardTitle>\n        <CardDescription>\n          Панель обновит базу провайдеров на контроллере. Сборку и отправку на узлы вы запускаете отдельно.')
  change('Фоновая загрузка из интернета в SQLite на контроллере (этап 1)','Загружать свежие данные по расписанию')
  change('Сейчас: {intervalLabel(draft.interval_days)} в {draft.refresh_time} UTC','Время указано по UTC')
  change('<CardContent className="space-y-4">','<CardContent className="space-y-4"><div className="rt-plan"><CalendarClock size={23}/><div><span>{dirty?"После сохранения":"Текущее расписание"}</span><strong>{draft.enabled?intervalLabel(draft.interval_days)+" в "+draft.refresh_time+" UTC":"Только ручная загрузка"}</strong></div></div>')
  change('disabled={!dirty || saving}','disabled={!dirty || saving || (draft.enabled&&!draft.refresh_time)}')
 }
 if(name==='CidrPipelineTab'){
  change('className="space-y-6"','className="rt-stages space-y-6"')
  change('key={item.id}','key={item.id} data-progress={isCurrent?"active":step?.status}')
  change('<Icon size={13} />','<Icon size={16} />')
  change(/Загрузка из интернета в SQLite[\s\S]*?Узлы не затрагиваются\./,'Выберите списки для обновления. Можно загрузить один список или сразу несколько.')
  change('Оценка (dry-run) считает бюджет маршрутов по локальной БД — файлы на контроллере и узлах не меняются.','«Оценить» покажет число маршрутов без изменения файлов.')
  change('Сгенерировать из БД','Собрать списки')
  change('Сгенерировать (','Собрать (')
  change('const [clearing, setClearing]', 'const [estimateKey,setEstimateKey]=useState("")\n  const selectionKey=JSON.stringify([selectedProviderFiles,cidrDb?.total_cidrs,cidrDb?.last_refresh_finished,filterAntifilter])\n  const [clearing, setClearing]')
  change('onClick={onEstimate}', 'onClick={()=>{setEstimateKey(selectionKey);onEstimate()}}')
  change('«Оценить» покажет число маршрутов без изменения файлов.', '{estimateKey===selectionKey ? "В выбранных списках сетей до фильтрации: "+selectedProviderFiles.reduce((sum,key)=>sum+(cidrDb?.providers?.[key]?.cidr_count??0),0)+". Файлы не изменены." : "«Оценить» покажет число сетей до фильтрации без изменения файлов."}')
  change('Очистить данные CIDR БД?','Удалить списки из базы?')
  change('Инициатор','Кто запустил')
  change('Загрузить готовую CIDR БД с GitHub?', 'Загрузить готовую базу с GitHub?')
  change('Необратимо на контроллере','Удаление данных')
  change('Готовая БД с GitHub','Готовая база с GitHub')
  change('Свои ASN/CIDR','Добавить ASN или сеть')
  change('Очистить БД','Очистить базу')
 }
 if(name==='ProviderFileSelection'){
  change(/Отметьте одного[\s\S]*?на узле используются файлы.*\./,'Отметки влияют на подготовку файлов, отправку и резервный сбор. База с GitHub загружается целиком.')
  change('group relative rounded-md border transition-all','rt-choice group relative rounded-md border transition-all')
 }
 if(name==='ProviderEditorDialog'){
  change(/Содержимое [^\n]+выгрузится в CIDR-БД\./,'Все сети из этого файла будут удалены. На узле маршруты изменятся только после применения.')
  change('<AppDialog','<AppDialog className="rt-modal rt-editor"')
  change('className="min-h-[24rem] font-mono text-xs"','aria-label="Сети провайдера" className="font-mono text-xs"')
  change('<Textarea','<div className="rt-editor-label"><strong>Сети IPv4</strong><span>По одной сети в строке</span></div><Textarea')
  change('Редактирование ${filename}','Файл на узле · ${filename}')
 }
 if(name==='CustomProviderWizardDialog'){
  change('title="Свои ASN/CIDR"','title="Добавить ASN или сеть"')
  change(/description="Записи попадут[^"]+"/,'description="Сначала записи сохранятся в базе. Чтобы отправить их на узлы, соберите списки и выполните развёртывание."')
  change('confirmLabel="Добавить в БД"','confirmLabel="Добавить в базу"')
  change('<div className="space-y-4 py-2">','<div className="rt-wizard space-y-4 py-2">')
  change('CIDR (по одному на строку)','Сети IPv4 в формате CIDR')
  change('ASN (AS12345 или 12345)','Номера сетей (ASN)')
  change('rows={5}','rows={3}')
 }
 if(name==='ConfirmActionDialog')change('className="mt-2 block"','className="rt-confirm-target mt-2 block"')
 return s.replaceAll('<ConfirmDialog\n','<ConfirmDialog className="rt-modal rt-confirm"\n')
}
