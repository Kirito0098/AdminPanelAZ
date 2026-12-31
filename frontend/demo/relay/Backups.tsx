import {useEffect,useRef,useState} from 'react'
import {TriangleAlert} from 'lucide-react'
import {Link,useLocation} from 'react-router-dom'
import {Archive,Clock,HardDrive,History,Server,ShieldCheck,Plus,ChevronRight,RotateCcw,Trash2,Search,Download,Send,Lock,Upload,Check,Pin,Pencil,Ellipsis} from 'lucide-react'
import {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuItem,DropdownMenuSeparator} from '@/components/ui/dropdown-menu'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {isNodeHaReplica} from '@/lib/nodeHa'
import {useNode} from '@/context/NodeContext'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {getBackups,createDemoBackup,editDemoBackup,deleteBackup,restoreBackup,getPreRestoreSnapshots,rollbackToPreRestoreSnapshot,deletePreRestoreSnapshot,getBackupSettings,updateBackupSettings} from '@/api/client'
import type {BackupEntry,BackupSettings,PreRestoreSnapshot} from '@/types'

type Action='edit'|'create'|'restore'|'remove'|'rollback'|'discard'|'import'|'delivery'|'download'
const origins={update:'Перед обновлением',auto:'Автоматическая',manual:'Ручная',imported:'Загруженная'}
type Preview={comparison?:{before:number,after:number,added:number,removed:number}[]}
type Entry=BackupEntry & Preview & {origin:keyof typeof origins,pinned:boolean,comment:string,delivery?:{name:string,delivered:boolean}[]}
type Point=PreRestoreSnapshot & Preview
type Prompt={action:Action,file?:Entry,point?:Point}
const titles={edit:'Свойства архива',create:'Создать копию',restore:'Восстановить панель?',remove:'Удалить архив?',rollback:'Откатить только панель?',discard:'Удалить точку отката?',import:'Загрузка архива',delivery:'Новая копия для Telegram',download:'Скачивание архива'}
const verbs={edit:'Сохранить',create:'Создать копию',restore:'Восстановить',remove:'Удалить архив',rollback:'Откатить панель',discard:'Удалить точку',import:'Добавить пример',delivery:'Создать и отправить',download:'Закрыть'}
const size=(n:number)=>n>=1048576?(n/1048576).toFixed(2)+' МБ':Math.ceil(n/1024)+' КБ'
const date=(v:string)=>new Date(v).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'})
const parts=(a:BackupEntry)=>a.components.map(k=>({panel:'Панель',configs:'Списки AntiZapret',awg2:'AWG 2.0'})[k]||k).join(' · ')
const vpnCopies:{id:number,name:string,at:string}[]=[]
function DeliveryResult({items}:{items:Entry['delivery']}){
 return items?<div className="bk-delivery" role="status"><b>Telegram · результат в демо</b>
 {items.map(item=><small key={item.name} data-failed={!item.delivered}>{item.name} · {item.delivered?'Доставлен':'Не доставлен. Архив сохранён на VPN-узле.'}</small>)}</div>:null
}
function Choice({label,on,change,disabled=false}){
 return <div className="bk-choice"><span>{label}</span><Switch aria-label={label} checked={on} disabled={disabled} onCheckedChange={change}/></div>
}

export default function Backups({nodeMode}){
 const {activeNode:source,activeNodeHa:ha,nodes,syncGroups}=useNode()
 const {isEnabled}=useFeatureModules()
 const readonly=useHaReplicaReadonly()
 const [files,list]=useState<Entry[]>([]),[points,showPoints]=useState<Point[]>([])
 const [saved,save]=useState<BackupSettings>(),[draft,set]=useState<BackupSettings>()
 const [error,fail]=useState(''),[note,tell]=useState(''),[busy,wait]=useState(false)
 const initialArchive=useLocation().state?.archive
 const archiveName=typeof initialArchive==='string'&&!nodeMode?initialArchive:''
 const [prompt,open]=useState<Prompt|null>(null),[view,tab]=useState(0),[term,search]=useState(archiveName)
 const [routes,pickRoutes]=useState(false),[awg,pickAwg]=useState(false),[full,pickFull]=useState(false)
 const [target,pickTarget]=useState(''),[password,typePassword]=useState(''),[restoreNext,chain]=useState(false)
 const [simulateFailure,simulate]=useState(false)
 const [selected,expand]=useState(archiveName)
 const [lastDelivery,showDelivery]=useState<Entry['delivery']>()
 const [comment,annotate]=useState(''),[pinned,pin]=useState(false),[undo,offerUndo]=useState<Point>()
 const more=useRef<HTMLButtonElement>(null)
 const menuAction=useRef(false)
 function fromMenu(p:Prompt){
  menuAction.current=true
  ask(p)
 }
 const notice=useRef<HTMLElement>(null)
 useEffect(()=>{
  if(nodeMode){tell('');fail('');open(null);showDelivery(undefined)}
 },[nodeMode,source?.id])
 useEffect(()=>{
  if((!undo&&!lastDelivery)||prompt||!note)return
  const frame=requestAnimationFrame(()=>notice.current?.scrollIntoView({block:'center'}))
  return ()=>cancelAnimationFrame(frame)
 },[undo,prompt,note,lastDelivery])
 const dirty=JSON.stringify(draft)!==JSON.stringify(saved)
 useUnsavedGuard(dirty)
 const locked=readonly||busy
 async function refresh(){
  const [a,b]=await Promise.all([getBackups(),getPreRestoreSnapshots()])
  list(a as Entry[]);showPoints(b);return b
 }
 async function load(){
  fail('')
  try{const [prefs]=await Promise.all([getBackupSettings(),refresh()]);save(prefs);set(prefs)}
  catch{fail('Не удалось получить архивы и настройки.')}
 }
 useEffect(()=>{void load()},[])
 if(!draft||!saved)return <div role="status">{error?<Button variant="outline" onClick={load}>{error} Повторить</Button>:'Загружаем архивы…'}</div>
 const last=files.find(a=>a.origin!=='imported')
 const interval=saved.auto_backup_days*86400000
 const nextRun=saved.last_auto_backup_at?Date.parse(saved.last_auto_backup_at)+interval:0
 const overdue=saved.auto_backup_enabled&&nextRun<Date.now()
 const age=last?Date.now()-Date.parse(last.created_at):0
 const stale=age>=interval
 const status=!last?'Нет локальных копий':(stale?'Копия устарела':'Копия актуальна')+' · '+(age<86400000?'менее суток назад':Math.floor(age/86400000)+' дн. назад')
 const health=saved.auto_backup_enabled?(saved.last_auto_backup_error?'Ошибка автокопии':overdue?'Пропущен запуск':'По расписанию'):'Автокопии выключены'
 const comparison=(prompt?.file||prompt?.point)?.comparison
 const expiring=files.filter(a=>!a.pinned).slice(Math.max(0,saved.retention_count-(pinned?0:1)))
 const rows=files.filter(a=>[a.file_name,a.node_name,parts(a),a.comment,origins[a.origin],a.pinned?'закреплено':''].join(' ').toLowerCase().includes(term.trim().toLowerCase()))
 const vpn=vpnCopies.filter(a=>a.id===source?.id)
 const patch=(values:Partial<BackupSettings>)=>{set({...draft,...values});tell('');fail('')}
 const invalid=!Number.isInteger(draft.retention_count)||draft.retention_count<1||draft.retention_count>30||draft.auto_backup_enabled&&(!Number.isInteger(draft.auto_backup_days)||draft.auto_backup_days<1||draft.auto_backup_days>90)
 const layered=prompt?.file?.components.some(k=>k==='configs'||k==='awg2')
 const targets=nodes.filter(n=>n.node_kind!=='proxy'&&!isNodeHaReplica(n.id,syncGroups)&&(!prompt?.file?.components.includes('awg2')||n.awg2_installed))
 const destination=targets.find(n=>String(n.id)===target)
 const needsPassword=prompt?.action==='restore'&&prompt.file?.encrypted
 function ask(p:Prompt){
  showDelivery(undefined)
  annotate(p.file?.comment||'');pin(!!p.file?.pinned)
  pickTarget('');typePassword('');chain(false)
  fail('')
  if(!undo||p.point!==undo){offerUndo(undefined);tell('')}
  if(p.action==='create'||p.action==='delivery'){pickRoutes(false);pickAwg(false);pickFull(!!nodeMode&&!!source);simulate(false)}
  open(p)
 }
 async function submit(){
  if(locked||invalid)return
  wait(true);fail('')
  try{
   const payload={...draft,demo_protected:draft.backup_password_set,auto_backup_days:draft.auto_backup_enabled?draft.auto_backup_days:saved.auto_backup_days}
   const next=await updateBackupSettings(payload)
   save(next);set(next);showDelivery(undefined);tell('Настройки копий сохранены в демо.')
  }catch{fail('Не удалось сохранить настройки. Черновик сохранён на экране.')}finally{wait(false)}
 }
 async function run(){
  if(!prompt||busy)return
  const {action,file,point}=prompt
  if(action==='download'){open(null);return}
  if(readonly)return
  if((needsPassword||action==='delivery'&&password)&&password!=='relay-demo'){fail('Пароль не подходит. Введите тестовый пароль relay-demo.');return}
  if(action==='restore'&&target&&!destination){fail('Проверьте выбранный узел.');return}
  wait(true);fail('')
  try{
   let result='',snapshotId:string|undefined
   if(action==='edit'&&file){
    await editDemoBackup({file_name:file.file_name,pinned,comment})
    result='Свойства архива сохранены.'
   }else if(action==='create'||action==='delivery'||action==='import'){
    const create=action!=='import'
    const a:Entry=await createDemoBackup({
     include_configs:create&&routes,include_awg2_backup:create&&awg,include_antizapret_backup:create&&full,
     send_to_telegram:send,demo_protected:action==='delivery'&&!!password,demo_vpn_failure:send&&full&&simulateFailure,
     imported:!create,comment,pinned
    })
    if(create&&full&&source)vpnCopies.unshift({id:source.id,name:'backup-'+source.id+'-'+a.file_name.split('_').pop()?.split('.')[0]+'.tar.gz',at:a.created_at})
    result=(create?'Создана копия · ':'Добавлен пример из текущих данных демо · ')+a.file_name+(create&&full?' и отдельный архив VPN · '+source?.name:'')
    showDelivery(a.delivery)
    if(a.delivery)result=a.delivery.every(item=>item.delivered)?'Копия создана. Telegram · в демо доставлено '+a.delivery.length+' из '+a.delivery.length+'.':'В Telegram доставлен только архив панели. Архив VPN не доставлен и сохранён на узле «'+source?.name+'».'
    search('');tab(0);expand(a.file_name)
    if(!create&&restoreNext){
     await refresh()
     ask({action:'restore',file:a})
     return
    }
   }else if(action==='restore'&&file){
    const response=await restoreBackup(file.file_name,{skipNodeLayers:!destination,nodeId:destination?.id})
    snapshotId=(response as {snapshot_id?:string}).snapshot_id
    result=destination?'Восстановлены панель и данные узла «'+destination.name+'». Откат вернёт только панель.':'Панель восстановлена без замены файлов VPN.'
   }else if(action==='rollback'&&point){
    await rollbackToPreRestoreSnapshot(point.snapshot_id)
    result='Панель возвращена к точке отката. Данные VPN остались без изменений.'
   }else if(action==='remove'&&file){
    await deleteBackup(file.file_name);result='Удалён архив · '+file.file_name
   }else if(action==='discard'&&point){
    await deletePreRestoreSnapshot(point.snapshot_id);result='Точка отката удалена.'
   }
   offerUndo(undefined);open(null);tell(result)
   try{const updated=await refresh();if(snapshotId)offerUndo(updated.find(p=>p.snapshot_id===snapshotId))}catch{fail('Операция выполнена. Не удалось обновить список.')}
  }catch{fail('Операция не выполнена. Проверьте выбранную копию и повторите.')}finally{wait(false)}
 }
 const action=prompt?.action
 const risk=action&&['restore','remove','discard','rollback'].includes(action)
 const info=action==='download'
 const partialDelivery=lastDelivery?.some(item=>!item.delivered)
 const send=isEnabled('telegram')&&(action==='delivery'||action==='create'&&saved.telegram_on_backup)
 const createButton=<div className="bk-actions bk-create">
 {isEnabled('telegram')&&<Button variant="outline" disabled={locked||nodeMode&&!source} onClick={()=>ask({action:'delivery'})}><Send size={16}/>Копия в Telegram</Button>}
 <Button disabled={locked||nodeMode&&!source} onClick={()=>ask({action:'create'})}><Plus size={16}/>Создать копию</Button></div>
 return <div className="st bk">
 {readonly&&<small>Резервный узел · только просмотр</small>}
 {note&&<small ref={notice} role={partialDelivery?'alert':'status'} data-warning={partialDelivery} className="st-notice">{partialDelivery?<TriangleAlert size={16}/>:<Check size={16}/>}<span>{note}</span>{undo&&<Button variant="outline" disabled={locked} onClick={()=>ask({action:'rollback',point:undo})}><History size={15}/>Откатить панель</Button>}</small>}
 {error&&!prompt&&<small role="alert" className="st-alert">{error}</small>}
 {nodeMode?<><section>
 <div className="st-line"><h2><Server/>{source?.name||'Выберите VPN-узел'}</h2>{createButton}</div>
 {note&&<DeliveryResult items={lastDelivery}/>}
 <small>{ha?.group_name?'HA · '+ha.group_name+' · ':''}Полный архив AntiZapret хранится на этом узле. Восстановление выполняется на VPN-сервере.</small>
 {vpn.length?vpn.map(v=><div className="st-line st-divider" key={v.name}><b>{v.name}</b><small>{date(v.at)}</small></div>):<div className="st-empty"><HardDrive size={20}/><b>Копий узла в этом сеансе нет</b><small>При создании выберите полный архив VPN.</small></div>}
 </section><section><h2><Clock/>Общее расписание</h2><small>{saved.auto_backup_enabled?'Интервал · '+saved.auto_backup_days+' дн.':'Автоархивация выключена'}</small><Link to="/settings/backup">К настройкам копий панели →</Link></section></>:<>
 <section><div className="st-line"><h2><ShieldCheck/>Копии панели</h2>{createButton}</div>
 <div className="st-stats">
 <div><small>Последняя копия</small><b>{last?date(last.created_at):'Нет копий'}</b></div>
 <div><small>Архивов</small><b>{files.length}</b></div>
 <div><small>Занято</small><b>{size(files.reduce((sum,a)=>sum+a.size_bytes,0))}</b></div>
 <div><small>Следующий запуск</small><b>{!saved.auto_backup_enabled?'Выключена':overdue?'Ожидает запуска':date(new Date(nextRun).toISOString())}</b></div></div>
 <small className="bk-health" data-warning={stale||overdue||!last||!!saved.last_auto_backup_error}>{status} · {health}</small>
 <small>Демо · снимки хранятся в памяти до перезагрузки. Файлы на сервере не создаются.</small></section>
 <div className="st-grid"><section>
 <div className="st-line bk-tools"><div className="st-picks">{['Архивы','Точки отката'].map((t,i)=><button key={t} aria-pressed={i===view} onClick={()=>tab(i)}>{t} · {i?points.length:files.length}</button>)}</div>
 {!view&&<Button disabled={locked} variant="outline" onClick={()=>ask({action:'import'})}><Upload size={16}/>Загрузить</Button>}</div>
 {view===0?<><label className="bk-search"><Search size={16}/><input type="search" aria-label="Поиск по архивам" placeholder="Архив, комментарий, тип или узел" value={term} onChange={e=>search(e.target.value)}/></label>
 {rows.map(file=><div key={file.file_name} className="st-divider">
 <button className="bk-row" aria-expanded={selected===file.file_name} onClick={()=>expand(selected===file.file_name?'':file.file_name)}>
  {file.pinned?<Pin aria-label="Закреплено" size={18}/>:<Archive size={18}/>}<div><b>{file.comment||file.file_name}</b><small className="bk-caption"><span>{origins[file.origin]}</span> {date(file.created_at)} · {parts(file)}</small></div>{file.encrypted&&<Lock aria-label="С меткой защиты" size={16}/>}<span>{size(file.size_bytes)}</span><ChevronRight size={16}/></button>
 {selected===file.file_name&&<div className="bk-detail"><small>{file.comment&&<>{file.file_name}<br/></>}{file.summary}{file.node_name?' · Источник VPN · '+file.node_name:''}</small>
 <DeliveryResult items={file.delivery}/>
 <div className="bk-actions"><Button variant="outline" onClick={()=>ask({action:'download',file})}><Download/>Скачать</Button>
 <Button disabled={locked} variant="outline" onClick={()=>ask({action:'restore',file})}><RotateCcw/>Восстановить</Button>
 <DropdownMenu modal={false}>
 <DropdownMenuTrigger asChild><Button ref={more} className="bk-menu-trigger" variant="outline" aria-label="Ещё действия с архивом"><Ellipsis/><span>Ещё</span></Button></DropdownMenuTrigger>
 <DropdownMenuContent className="bk-menu" align="end" onCloseAutoFocus={e=>{if(menuAction.current)e.preventDefault()}}>
 <DropdownMenuItem disabled={locked} onSelect={()=>fromMenu({action:'edit',file})}><Pencil/>Свойства</DropdownMenuItem>
 <DropdownMenuSeparator/>
 <DropdownMenuItem className="bk-delete" disabled={locked||file.pinned} onSelect={()=>fromMenu({action:'remove',file})}><Trash2/>{file.pinned?'Удалить · закреплено':'Удалить архив'}</DropdownMenuItem>
 </DropdownMenuContent></DropdownMenu></div></div>}</div>)}
 {!rows.length&&<div className="st-empty"><Archive size={20}/><b>{files.length?'Архивы не найдены':'Сохранённых копий нет'}</b>{term&&<Button variant="outline" onClick={()=>search('')}>Сбросить поиск</Button>}</div>}</>:<>
 <small>Хранятся три последние точки панели. Списки AntiZapret и настройки AWG 2.0 остаются на VPN-узле и в точку отката не входят.</small>
 {!points.length&&<div className="st-empty"><History size={20}/>Точки появятся после первого восстановления.</div>}
 {points.map(point=><div className="st-line st-divider" key={point.snapshot_id}><div><b>{date(point.created_at)}</b><small>Только панель · № {point.snapshot_id.replace('point-','')} · {size(point.size_bytes)}</small></div><div className="bk-actions"><Button variant="outline" disabled={locked} onClick={()=>ask({action:'rollback',point})}>Откатить</Button><Button disabled={locked} variant="outline" aria-label="Удалить точку" onClick={()=>ask({action:'discard',point})}><Trash2/></Button></div></div>)}</>}
 </section>
 <aside><section><h2><Clock/>Расписание и хранение</h2>
 <Choice label="Создавать автоматически" on={draft.auto_backup_enabled} disabled={locked} change={auto_backup_enabled=>patch({auto_backup_enabled})}/>
 {draft.auto_backup_enabled&&<><label>Интервал, 1–90 дней<input type="number" min={1} max={90} disabled={locked} value={draft.auto_backup_days||''} onChange={e=>patch({auto_backup_days:+e.target.value})}/></label>
 <Choice label="Полный архив AntiZapret" on={draft.backup_az_enabled} disabled={locked} change={backup_az_enabled=>patch({backup_az_enabled})}/>
 {isEnabled('awg2')&&<Choice label="Добавлять AWG 2.0" on={draft.backup_awg2_enabled} disabled={locked} change={backup_awg2_enabled=>patch({backup_awg2_enabled})}/>}</>}
 <label>Хранить копий, 1–30<input type="number" disabled={locked} min={1} max={30} value={draft.retention_count||''} onChange={e=>patch({retention_count:+e.target.value})}/></label>
 <Choice label="Защита паролем" on={draft.backup_password_set} disabled={locked} change={backup_password_set=>patch({backup_password_set})}/>
  {draft.backup_password_set&&<small>Тестовый пароль для новых архивов · <b>relay-demo</b>. Изменение не затрагивает старые копии.</small>}
 {isEnabled('telegram')&&<Choice label="Отправлять в Telegram" on={draft.telegram_on_backup} disabled={locked} change={telegram_on_backup=>patch({telegram_on_backup})}/>}
 <small>Закреплённые копии хранятся сверх лимита. Очистка при добавлении архива.</small>
 {invalid&&<small role="alert" className="st-alert">Проверьте диапазоны значений.</small>}
 <div className="bk-actions">{dirty&&<Button variant="outline" disabled={busy} onClick={()=>set(saved)}>Отменить</Button>}<Button disabled={locked||invalid||!dirty} onClick={submit}>Сохранить</Button></div></section>
 <section><h2><HardDrive/>Данные VPN</h2><small>Источник · {source?.name||'Узел не выбран'}. Архив VPN и копия панели хранятся отдельно.</small><Link to="/settings/backup?part=nodeBackup">Перейти к копиям узла →</Link></section></aside>
 </div></>}
 <Dialog open={!!prompt} onOpenChange={v=>{if(!v&&!busy){open(null);fail('')}}}>
 {prompt&&action&&<DialogContent className="st-dialog bk-dialog" onCloseAutoFocus={e=>{
  typePassword('')
  if(menuAction.current){
   menuAction.current=false
   if(more.current){e.preventDefault();more.current.focus()}
  }
 }}><DialogHeader><DialogTitle>{titles[action]}</DialogTitle>
 <DialogDescription>{prompt.file?.file_name||prompt.point?.snapshot_id||'Только тестовые данные текущего сеанса.'}</DialogDescription></DialogHeader>
 {(action==='create'||action==='delivery')&&<>
 <h3><Archive size={16}/>Копия панели</h3><small>Снимок демо включает учётные записи, списки клиентов, узлы и метки.</small>
 <h3><Server size={16}/>Источник VPN · {source?.name||'Не выбран'}</h3>
 <Choice label="Списки маршрутизации AntiZapret" on={routes} disabled={!source||busy} change={pickRoutes}/>
 {isEnabled('awg2')&&<Choice label="Слой AWG 2.0" on={awg} disabled={!source?.awg2_installed||busy} change={pickAwg}/>}
 <Choice label="Отдельный полный архив VPN" on={full} disabled={!source||busy} change={pickFull}/>
 <small>{full?'Два файла · панель и VPN-узел.':'Один файл · панель.'} Полный архив AntiZapret восстанавливается на VPN-сервере.</small>
 {send&&<div className="bk-plan"><h3><Send size={16}/>Telegram · {full?'2 файла':'1 файл'}</h3>
 <small>В демо доставка проверяется без отправки в Telegram.</small>
 {saved.backup_password_set?<small>Используется сохранённый пароль. Изменить защиту можно в настройках копий панели.</small>:action==='delivery'&&<label>Пароль для этой копии
 <input type="password" autoComplete="new-password" value={password} placeholder="Тестовый пароль · relay-demo" disabled={busy} onChange={e=>{typePassword(e.target.value);fail('')}}/>
 {password&&<button type="button" className="bk-reset" disabled={busy} onClick={()=>{typePassword('');fail('')}}>Сбросить пароль</button>}</label>}
 {!saved.backup_password_set&&!password&&<small>Без пароля отправка доступна только в личные чаты.</small>}
 {full&&<Choice label="Смоделировать сбой доставки VPN-архива" on={simulateFailure} change={simulate} disabled={busy}/>}
 </div>}</>}
 {action==='import'&&<><p>Форматы .tar.gz и .tar.gz.enc до 200 МБ. Для примера используем снимок текущего состояния панели.</p>
 <Choice label="Перейти к восстановлению после добавления" on={restoreNext} change={chain} disabled={busy}/>
 <small>Перед заменой данных потребуется отдельное подтверждение.</small></>}
 {['edit','create','import','delivery'].includes(action)&&<>
 <label>Комментарий<input maxLength={120} value={comment} disabled={busy} placeholder="Например, перед обновлением панели" onChange={e=>annotate(e.target.value)}/></label>
 <Choice label="Закрепить архив панели" on={pinned} change={pin} disabled={busy}/>
 {pinned&&<small>Хранится сверх лимита. Для удаления сначала открепите архив.</small>}
 {action!=='edit'&&expiring.length>0&&<div className="bk-plan bk-risk"><b>Будут удалены по лимиту · {expiring.length}</b><small>{expiring.map(a=>a.comment||a.file_name).join(', ')}</small></div>}
 </>}
 {action==='download'&&<p>Архив существует только в памяти демо. Для проверки восстановления используйте эту копию в списке.</p>}
 {(action==='restore'||action==='rollback')&&<>
 <div className="bk-plan"><h3><Archive size={16}/>Панель · {date((prompt.file||prompt.point)!.created_at)}</h3>
 <small>Заменятся учётные записи, клиенты, узлы и метки. Адрес панели сохранится.</small>
 {comparison&&<table className="bk-diff"><thead><tr><th>Состав</th><th>Сейчас → после</th><th>Добавится</th><th>Исчезнет</th></tr></thead><tbody>
 {comparison.map((c,i)=><tr key={i} data-unchanged={!c.added&&!c.removed}><th>{['Пользователи','Клиенты','Узлы'][i]}</th><td>{c.before} → {c.after}</td><td>{c.added?'+'+c.added:'—'}</td><td data-loss={!!c.removed}>{c.removed?'−'+c.removed:'—'}</td></tr>)}</tbody></table>}
 </div>
 {layered&&<label>Куда восстановить данные VPN
 <select value={target} onChange={e=>pickTarget(e.target.value)} disabled={busy}>
 <option value="">Только панель · не менять VPN</option>
 {targets.map(n=><option key={n.id} value={n.id}>{n.name}{n.id===prompt.file?.restore_node_id?' · исходный узел':''}</option>)}
 </select></label>}
 {layered&&<small>Источник · {prompt.file?.node_name||'неизвестен'}. Для восстановления доступны основные узлы HA и независимые VPN-узлы.</small>}
 <div className={destination?'bk-plan bk-risk':'bk-plan'}>
 <h3><Server size={16}/>{destination?.name||'VPN останется без изменений'}</h3>
 {destination&&<small>Будут заменены {prompt.file!.components.filter(k=>k!=='panel').map(k=>k==='configs'?'списки AntiZapret':'настройки AWG 2.0').join(' и ')}. Точка отката панели их не восстановит. Перед заменой сохраните копию данных узла.</small>}</div>
 {needsPassword&&<label>Пароль архива<input autoFocus type="password" autoComplete="off" placeholder="Тестовый пароль · relay-demo" value={password} onChange={e=>{typePassword(e.target.value);fail('')}}/></label>}
 <small>Сначала сохраним состояние панели. {points.length>=3?'Самая старая из трёх точек отката будет удалена.':'Доступны три последние точки отката.'}</small></>}
 {(action==='remove'||action==='discard')&&<p>Снимок будет удалён из сеанса. Вернуться к нему больше не получится. Текущие данные останутся без изменений.</p>}
 {error&&<p role="alert">{error}</p>}
 <DialogFooter className="bk-footer">{!info&&<Button disabled={busy} variant="outline" onClick={()=>{open(null);fail('')}}>Отменить</Button>}<Button key={action} disabled={busy||(!info&&readonly)||!!needsPassword&&!password} variant={risk?'destructive':'default'} onClick={run}>{action==='import'&&restoreNext?'Добавить и продолжить':verbs[action]}</Button></DialogFooter>
 </DialogContent>}
 </Dialog>
 </div>
}
