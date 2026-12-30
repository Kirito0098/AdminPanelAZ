import {useEffect,useState,useRef} from 'react'
import {apiFetch} from '@/api/http'
import {useNotifications} from '@/context/NotificationContext'
import {Button} from '@/components/ui/button'
import {Download,RefreshCw} from 'lucide-react'

const fmt=s=>new Date(s).toLocaleString('ru-RU',{timeZone:'UTC',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'})+' UTC'

export function SnapshotStatus({metadata,download,disabled=false}){
 const [info,setInfo]=useState(metadata),[checking,setChecking]=useState(false),[error,setError]=useState('')
 const {error:notify,dismiss}=useNotifications()
 const notice=useRef<string|null>(null)
 useEffect(()=>{
  let active=true

  apiFetch('/routing/cidr-db/snapshot/info').then(data=>{if(active){setInfo(data);setError(data.error||'')}}).catch(()=>{if(active)setError('Не удалось получить сведения о базе.')})
  return ()=>{active=false}
 },[metadata?.installed?.version,metadata?.empty,metadata?.notify])
 async function check(simulate_failure=false){
  if(notice.current){dismiss(notice.current);notice.current=null}
  setChecking(true)
  try{
   const next=await apiFetch('/routing/cidr-db/snapshot/check',{method:'POST',body:JSON.stringify({simulate_failure})})
   setInfo(next);setError('')
  }catch(e){
   const text=e instanceof Error?e.message:'Не удалось проверить версию.'
   setError(text)
   if(info?.notify)notice.current=notify(text)
  }finally{setChecking(false)}
 }
 const problem=error||info?.error
 const newer=info&&info.installed.version!==info.latest.version
 const checked=info?.checked_at&&!problem
 return <section className="rt-release">
  {info&&<div className="rt-versions">
   <div><small>Последний импорт с GitHub</small><strong>v{info.installed.version}</strong><span>Снимок от {fmt(info.installed.created_at)}</span></div>
   {download&&<div><small>Версия на GitHub</small><strong>{problem?'Ошибка проверки':!checked?'Не проверена':newer?'v'+info.latest.version:'База актуальна'}</strong>
    <span>{checked?(newer?'Доступно обновление':info.empty?'Можно восстановить списки':'Повторная загрузка не нужна'):'Демо · без подключения к сети'}</span></div>}
  </div>}
  {info?.empty&&<p>Некоторые списки удалены. Для их восстановления можно загрузить снимок повторно.</p>}
  {problem&&<p role="alert">{problem}</p>}
  {download&&<>
   <div className="rt-release-buttons">
    <Button size="sm" variant={checked&&(newer||info.empty)?'outline':'default'} disabled={checking||disabled} onClick={()=>check()}><RefreshCw size={15}/>{checking?'Проверяем…':problem?'Повторить проверку':'Проверить обновления'}</Button>
    {checked&&(newer||info.empty)&&<Button size="sm" disabled={checking||disabled} onClick={download}><Download size={15}/>{newer?'Скачать с GitHub':'Восстановить списки'}</Button>}
   </div>
   <button type="button" className="rt-sim" disabled={checking||disabled} onClick={()=>check(true)}>Демо · проверить сбой GitHub</button>
  </>}
 </section>
}
