import {useEffect,useState} from 'react'
import {AlertTriangle,CheckCircle2,CloudOff,Inbox,RefreshCw,Server,RotateCw,X,Info} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {apiFetch} from '@/api/http'

export function useScenario(){
 const [mode,set]=useState(window.azScenario||'normal')
 useEffect(()=>{
  const change=()=>set(window.azScenario||'normal')
  window.addEventListener('relay-az-mode',change)
  return ()=>window.removeEventListener('relay-az-mode',change)
 },[])
 const clear=()=>{window.azScenario='normal';set('normal')}
 return [mode,clear]
}
export function AzMessage({title,children,variant='warning',onClose}){
 return <div role="alert" className="az-message" data-tone={variant}>
  {variant==='info'?<Info size={18}/>:<AlertTriangle size={18}/>}
  <div><strong>{title}</strong><div>{children}</div></div>
  {onClose&&<button aria-label="Закрыть сообщение" onClick={onClose}><X size={16}/></button>}
 </div>
}
export function AzFallback({mode,node,error,retry,example}){
 const loading=mode==='loading',empty=mode==='empty'
 const Icon=empty?Inbox:CloudOff
 return <div className="az-fallback">
  <div className="az-head"><div><h1>AntiZapret</h1><p className="az-summary"><Server size={15}/>{node}</p></div></div>
  {loading?<div role="status"><div className="az-loading-title">Загружаем настройки узла… {example&&<Button variant="outline" size="sm" onClick={retry}>Завершить загрузку</Button>}</div>
   <div className="az-skeleton" aria-hidden="true">{[1,2].map(n=><div key={n}>{[1,2,3,4,5].map(i=><i key={i}/>)}</div>)}</div></div>
  :<section role="alert"><Icon size={28}/><h2>{empty?'Нет параметров конфигурации':'Не удалось загрузить настройки'}</h2>
   <p>{empty?'Узел не вернул список параметров. Проверьте версию AntiZapret-VPN и агента на узле.':error||'Узел не отвечает. Проверьте подключение в разделе «Инфраструктура» или повторите запрос.'}</p>
   <Button variant="outline" onClick={retry}><RefreshCw size={15}/>Повторить</Button></section>}
 </div>
}
export function AzReview({open,onClose,scope,rows,restart,applying,busy,disabled,ha,submit,error}){
 const subnet=rows.some(x=>x.key.startsWith('alternative_'))
 return <Dialog open={open} onOpenChange={v=>{if(!v&&!busy)onClose()}}>
  <DialogContent className="az-confirm">
   <DialogHeader><DialogTitle>{applying?'Применить настройки AntiZapret?':'Сохранить изменения?'}</DialogTitle>
    <DialogDescription>{scope} · Изменений — {rows.length}</DialogDescription>
   </DialogHeader>
   <div className="az-diff"><div><span>Параметр</span><span>Было</span><span>Станет</span></div>
    {rows.map(r=><div key={r.key}><strong>{r.title}</strong><span>{r.from}</span><b>{r.to}</b></div>)}
   </div>
   {error&&<AzMessage title="Не удалось продолжить">{error}</AzMessage>}
   <AzMessage variant={restart||subnet?'warning':'info'} title={applying?'Обновление правил маршрутизации':restart?'Перезапустится служба antizapret':'Сохранение без перезапуска службы'}>
    {applying?(ha?ha.sync_mode==='auto'?'Основной узел передаст настройки репликам. Результат появится по каждому узлу.':'Автосинхронизация выключена. Реплики нужно синхронизировать вручную.':'Узел обновит списки и применит правила маршрутизации.'):restart?'На время перезапуска соединение может прерваться.':'После сохранения примените изменения на узле.'}
    {subnet&&<p>Потребуется пересобрать профили и переподключить клиентов.</p>}
    {rows.some(r=>r.key==='OPENVPN_BACKUP_TCP'&&r.to==='Вкл')&&<p>Проверьте, что порт 443 свободен для OpenVPN.</p>}
   </AzMessage>
   <DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>Отмена</Button>
    <Button disabled={busy||disabled} onClick={submit}>{busy?'Выполняется…':applying?'Применить настройки':'Сохранить изменения'}</Button>
   </DialogFooter>
  </DialogContent>
 </Dialog>
}
export function AzReport({rows,primary,onChange,disabled}){
 const [pending,setPending]=useState(null),[error,setError]=useState('')
 const manual=rows.some(r=>r.state==="manual")
 const failed=rows.some(r=>r.state==='failed')
 async function retry(id){
  setPending(id);setError('')
  try{
   const res=await apiFetch('/routing/antizapret-settings/retry',{method:'POST',body:JSON.stringify({primary,id})})
   onChange(res.report)
  }catch(e){setError(e.message)}finally{setPending(null)}
 }
 return <div className="az-report" role="status">
  <header><strong>{failed?'Настройки применены не везде':manual?'Ожидается ручная синхронизация':'Результат применения'} · {rows.filter(x=>x.state==='done').length} из {rows.length}</strong><button aria-label="Скрыть результат" onClick={()=>onChange([])}><X size={16}/></button></header>
  {rows.map(r=><div key={r.id} data-result={r.state}>
   {r.state==='done'?<CheckCircle2 size={16}/>:<AlertTriangle size={16}/>}
   <strong>{r.name}</strong><small>{r.role}</small>
   <span>{r.state==='done'?'Применено':r.state==='manual'?'Нужна ручная синхронизация':'Узел не ответил'}</span>
   {r.state==='failed'&&r.role==='Реплика'&&<Button size="sm" variant="outline" disabled={disabled||pending!=null} onClick={()=>retry(r.id)}><RotateCw size={14}/>{pending===r.id?'Повторяем…':'Повторить'}</Button>}
  </div>)}
  {error&&<p role="alert">{error}</p>}
 </div>
}
