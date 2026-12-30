import {useAuth} from '@/context/AuthContext'
import {useEffect,useState} from 'react'
import {Dialog,DialogContent,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {Button} from '@/components/ui/button'
import {Send,CheckCircle2,AlertCircle,MinusCircle,History,RefreshCw} from 'lucide-react'
import {Link} from 'react-router-dom'

// Synthetic examples only. Never store message bodies, bot credentials or chat IDs.
const time=(ago=0)=>new Date(Date.now()-ago*60000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})
let rows=[
 {title:'Успешный вход',who:'admin',at:time(3),status:'ok'},
 {title:'Узел недоступен',who:'operator',at:time(12),status:'error',reason:'Бот заблокирован. Попросите получателя открыть чат и запустить бота.'},
 {title:'Узел недоступен',who:'admin',at:time(12),status:'ok'},
 {title:'Ежедневная сводка',who:'admin',at:time(52),status:'ok'}
]
function DeliveryLog(){
 const [filter,choose]=useState('all')
 const filtered=rows.filter(r=>filter==='all'||r.status===filter)
 return <>
 <DialogTitle>История доставки</DialogTitle>
 <DialogDescription>Демо · примеры ответов Telegram и ваши локальные тесты. «Принято» означает, что Telegram принял запрос. Прочтение неизвестно.</DialogDescription>
 <div className="tg-filters">{[['all','Все'],['error','Ошибки'],['test','Тесты']].map(([key,label])=><Button key={key} size="sm" variant="outline" aria-pressed={filter===key} onClick={()=>choose(key)}>{label} · {key==='all'?rows.length:rows.filter(r=>r.status===key).length}</Button>)}</div>
 <div className="tg-results">{filtered.map((r,i)=><div key={i}><div><b>{r.title}</b><small>{r.at} · {r.who}</small></div>
 <span data-state={r.status}>{{error:'Ошибка',ok:'Принято',test:'Локально'}[r.status]}</span>{r.reason&&<p>{r.reason}</p>}</div>)}
 {!filtered.length&&<p>Пока нет тестов. Откройте пример сообщения и нажмите «Тест только мне».</p>}</div></>
}
function Diagnostics({tg}){
 const s=tg.settings
 const [run,recheck]=useState(0),[stamp,setStamp]=useState('')
 useEffect(()=>{const timer=setTimeout(()=>setStamp(time()),450);return ()=>clearTimeout(timer)},[run])
 const relay=!!s.relay_node_ids.length
 const checks=s.relay_node_ids.map((id,i)=>{
  const node=s.relay_nodes.find(n=>n.id===id),result=s.relay_check?.find(n=>n.id===id)
  const problem=node?.unavailable_reason||result?.error
  return [(i?'Резерв '+i:'Основной')+' · '+(node?.name||'Узел '+id),problem||(!s.bot_token_set?'Нет токена':result?.ok?'Доступен':'Нет ответа'),!!s.bot_token_set&&!problem&&!!result?.ok]
 })
 const available=s.bot_token_set&&(!relay||checks.some(c=>c[2]))
 const webhook=s.webhook_registered&&!s.webhook_error
 const items=[
 ['Токен бота',s.bot_token_set?'Принят':'Добавьте токен',s.bot_token_set],
 ['Telegram API',!s.bot_token_set?'Без проверки':available?(relay?'Через узел':'Напрямую'):'Нет связи',s.bot_token_set?available:null],
 ['Webhook',relay?'Не нужен при опросе':!s.interactive_enabled?'Команды выключены':webhook?'Подключён':'Нужно подключить',relay||!s.interactive_enabled?null:webhook],
 ...checks]
 return <><DialogTitle>Диагностика бота</DialogTitle>
 <DialogDescription>Демо · проверка сохранённых настроек без запросов в Telegram. Черновики не учитываются.</DialogDescription>
 <div className="tg-results" aria-live="polite">{!stamp?<p>Проверяем настройки…</p>:items.map(([name,value,ok])=>{
 const Icon=ok===null?MinusCircle:ok?CheckCircle2:AlertCircle
 return <div key={name}><b>{name}</b><span data-state={ok===null?'skip':ok?'ok':'error'}><Icon size={15}/>{value}</span></div>})}</div>
 <div className="tg-actions"><small>{stamp&&'Проверено в '+stamp}</small><Button variant="outline" disabled={!stamp} onClick={()=>{setStamp('');recheck(run+1)}}><RefreshCw size={15}/>Повторить</Button></div></>
}
export default function TelegramPreview({tg}){
 const {user}=useAuth()
 const [draft,set]=useState(null)
 const me=tg.linkedAccounts.find(a=>a.id===user?.id)
 useEffect(()=>{
  const show=e=>set(e.detail)
  window.addEventListener('relay-telegram-preview',show)
  return ()=>window.removeEventListener('relay-telegram-preview',show)
 },[])
 function test(){
  if(!me||draft.done||!tg.settings?.bot_token_set)return
  rows=[{title:draft.title,who:user.username,at:time(),status:'test'},...rows].slice(0,50)
  set({...draft,done:true})
 }
 return <Dialog open={!!draft} onOpenChange={open=>{if(!open)set(null)}}>
 <DialogContent className="tg-preview">{draft?.mode==='history'?<DeliveryLog/>:draft?.mode==='diagnostics'?<Diagnostics tg={tg}/>:<>
 <DialogTitle>Пример сообщения</DialogTitle>
 <DialogDescription>Демо · сообщение останется в панели.</DialogDescription>
 {draft&&<><section><strong><Send size={16}/> @{draft.bot}</strong><h3>{draft.title}</h3>
 {draft.report?<><div className="tg-chart">{[23,40,35,55,47,76,62].map((x,i)=><i key={i} style={{height:x+'%'}}/>)}</div>
 <p>Узлы в сети · 3 из 3</p><p>Трафик за {draft.daily?'сутки':'неделю'} · {draft.daily?'42 ГБ':'294 ГБ'}</p></>:<p>{draft.event?'Событие панели · демонстрационные данные':'Проверка уведомлений AdminPanelAZ'}</p>}
 </section><p>Обычная рассылка · {draft.to||'нет получателей'}</p>
 {!me?<Link to="/settings/personal">Привязать Telegram в профиле ↗</Link>:draft.done?<div className="tg-actions"><small role="status">Тест для {user.username} записан локально</small><Button variant="outline" onClick={()=>set({mode:'history'})}><History size={15}/>История</Button></div>:<div className="tg-actions"><small>Получатель теста · {user.username}</small><Button disabled={!tg.settings?.bot_token_set} onClick={test}>Тест только мне</Button></div>}</>}
 </>}</DialogContent></Dialog>
}
