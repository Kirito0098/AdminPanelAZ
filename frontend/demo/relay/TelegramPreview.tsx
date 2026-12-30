import {useEffect,useState} from 'react'
import {Dialog,DialogContent,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {Send} from 'lucide-react'
export default function TelegramPreview(){
 const [draft,set]=useState(null)
 useEffect(()=>{
  const show=e=>set(e.detail)
  window.addEventListener('relay-telegram-preview',show)
  return ()=>window.removeEventListener('relay-telegram-preview',show)
 },[])
 return <Dialog open={!!draft} onOpenChange={open=>{if(!open)set(null)}}>
 <DialogContent className="tg-preview"><DialogTitle>Пример сообщения</DialogTitle>
 <DialogDescription>Демо · сообщение останется в панели.</DialogDescription>
 {draft&&<><section><strong><Send size={16}/> @{draft.bot}</strong><h3>{draft.title}</h3>
 {draft.report?<><div className="tg-chart">{[23,40,35,55,47,76,62].map((x,i)=><i key={i} style={{height:x+'%'}}/>)}</div>
 <p>Узлы в сети · 3 из 3</p><p>Трафик за {draft.daily?'сутки':'неделю'} · {draft.daily?'42 ГБ':'294 ГБ'}</p></>:<p>{draft.event?'Событие панели · демонстрационные данные':'Проверка уведомлений AdminPanelAZ'}</p>}
 </section><p>Получатели · {draft.to||'не выбраны'}</p></>}
 </DialogContent></Dialog>
}
