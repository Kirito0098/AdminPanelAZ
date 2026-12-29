import {Diagnosis} from './Care'
import {useEffect,useRef,useState} from 'react'
import {ArrowUpRight,Ellipsis,FileText,LockKeyhole,Paperclip,Reply,X,Zap} from 'lucide-react'

const desk=window.relayDesk
export const stages=['Новое','В работе','Ждём ответа','Решено']
const date=value=>value?new Date(value).toLocaleDateString('ru-RU'):'без срока'
const changed=()=>window.dispatchEvent(new Event('relay-case'))

export function useCaseRefresh(){
 const [,render]=useState(0)
 useEffect(()=>{
  const refresh=()=>render(n=>n+1)
  window.addEventListener('relay-case',refresh)
  return ()=>window.removeEventListener('relay-case',refresh)
 },[])
}

export function Stage({id}){
 const status=desk.ticket(id).status
 return <small className="case-stage" data-stage={status}>{stages[status]}</small>
}

export function CaseHead({id}){
 const info=desk.info(id),ticket=desk.ticket(id)
 if(!info)return null
 return <div className="case-head">
  <div className="case-presence" data-live={!!info.active}>
   {info.active?'Онлайн':'Офлайн'} · {info.until?'до '+date(info.until):'без срока'}
   <span> · {info.used} из {info.limit}</span>
  </div>
  <select aria-label="Статус обращения" data-stage={ticket.status} value={ticket.status}
    onChange={e=>{ticket.status=Number(e.target.value);changed();window.dispatchEvent(new Event('relay-status'))}}>
   {stages.map((s,i)=><option value={i} key={s}>{s}</option>)}
  </select>
 </div>
}

function Preview({file}){
 const ref=useRef(null)
 if(!file.image)return <a className="case-file" href={file.url} download={file.name}><FileText size={16}/>{file.name}</a>
 return <>
  <button className="case-image" onClick={()=>ref.current.showModal()}><img src={file.url} alt={file.name}/></button>
  <dialog ref={ref} className="mail-preview" onClick={()=>ref.current.close()} aria-label={file.name}>
   <img src={file.url} alt={file.name}/><button>Закрыть</button>
  </dialog>
 </>
}

export function Letter({message,id}){
 const ticket=desk.ticket(id),extra=ticket.sent.get(message.id)
 return <>
  <button className="case-reply" title="Ответить" aria-label="Ответить на сообщение" onClick={e=>{
    ticket.quote=message.text;changed()
    e.currentTarget.closest('.mail-chat').querySelector('.mail-compose textarea[aria-label="Ответ абоненту"]').focus()
  }}><Reply size={15}/></button>
  {extra?.quote && <blockquote>{extra.quote}</blockquote>}
  {(!extra?.attachment || extra.attachment.name!==message.text) && <p className="whitespace-pre-wrap break-words">{message.text.split(/(#\/p\/demo)/).map((part,i)=>part==='#/p/demo'?<a key={i} href={part}>Открыть портал</a>:part)}</p>}
  {extra?.attachment && <Preview file={extra.attachment}/>}
 </>
}

export function Tools({id,draft,setDraft,busy,max}){
 const info=desk.info(id),ticket=desk.ticket(id)
 const modal=useRef(null),picker=useRef(null),tools=useRef(null)
 const [panel,setPanel]=useState(''),[note,setNote]=useState(''),[feedback,setFeedback]=useState('')
 const [days,setDays]=useState(30)
 if(!info)return null
 const show=name=>{setFeedback('');setPanel(name);if(!modal.current.open)modal.current.showModal()}
 const insert=text=>{
  const result=(draft.trim()?draft+'\n':'')+text
  if(result.length>max){setFeedback('В ответе недостаточно места. Сократите текст.');return}
  setDraft(result);modal.current.close()
  tools.current.closest('.mail-compose').querySelector('textarea[aria-label="Ответ абоненту"]').focus()
 }
 const templates=[
  ['Приветствие','Здравствуйте, '+info.name+'! Чем могу помочь?'],
  ['Срок доступа',info.until?'Дата окончания доступа — '+date(info.until)+'.':'Доступ без ограничения по сроку.'],
  ['Подключение','Откройте портал, выберите устройство и скачайте конфигурацию. Импортируйте файл в приложение VPN и включите подключение.'],
  ['Диагностика','Уточните модель устройства и пришлите снимок ошибки. Скройте ключи, QR-коды и личные данные.'],
  ['Портал','Откройте личный портал в демо: #/p/demo']
 ]
 const shortcuts=['Шаблоны','Заметки','Действия']
 function removeFile(){
  if(ticket.attachment)URL.revokeObjectURL(ticket.attachment.url)
  ticket.attachment=null;changed()
 }
 return <div className="case-tools" ref={tools}>
  {ticket.quote && <div className="case-pending"><Reply size={15}/><span>{ticket.quote}</span><button aria-label="Отменить ответ" onClick={()=>{ticket.quote=null;changed()}}><X size={15}/></button></div>}
  {ticket.attachment && <div className="case-pending"><Paperclip size={15}/><span>{ticket.attachment.name}</span><button aria-label="Убрать файл" onClick={removeFile}><X size={15}/></button></div>}
  <div className="case-bar">
   <input type="file" hidden ref={picker} onChange={e=>{
    const f=e.target.files?.[0];e.target.value=''
    if(!f)return
    if(f.size>10*1024*1024){setFeedback('Файл больше 10 МБ');return}
    removeFile();setFeedback('')
    ticket.attachment={url:URL.createObjectURL(f),name:f.name,image:/^image\/(png|jpeg|webp|gif)$/.test(f.type)}
    changed()
   }}/>
   <button disabled={busy} title="Прикрепить файл до 10 МБ" aria-label="Прикрепить файл" onClick={()=>picker.current.click()}><Paperclip size={16}/></button>
   <Diagnosis owner={id} />
   {shortcuts.map((name,i)=><button key={name} disabled={busy} title={name} aria-label={name} onClick={()=>show(name)}>
    {[<Zap size={15}/>,<LockKeyhole size={15}/>,<Ellipsis size={18}/>][i]}
    <span>{name}</span>{i===1 && ticket.notes.length>0 && <b>{ticket.notes.length}</b>}
   </button>)}
  </div>
  {!panel && feedback && <p role="status">{feedback}</p>}
  <dialog className="case-modal" aria-label={panel} ref={modal} onClose={()=>{setPanel('');setFeedback('')}} onClick={e=>{if(e.target===modal.current)modal.current.close()}}>
   <div>
    <div className="case-title"><strong>{panel} · {info.name}</strong><button aria-label="Закрыть" onClick={()=>modal.current.close()}><X size={18}/></button></div>
    {panel==='Шаблоны' && templates.map(([name,text])=><button key={name} className="case-choice" onClick={()=>insert(text)}><strong>{name}</strong>{text}</button>)}
    {panel==='Заметки' && <>
     <p>Только для администраторов. Абонент не увидит эти записи.</p>
     <textarea aria-label="Внутренняя заметка" placeholder="Что важно знать коллегам?" rows={3} maxLength={1500} value={note} onChange={e=>setNote(e.target.value)}/>
     <button className="case-save" disabled={!note.trim()} onClick={()=>{
       ticket.notes.unshift({text:note.trim(),at:new Date().toLocaleString('ru-RU')});setNote('');changed()
     }}>Добавить заметку</button>
     {ticket.notes.map((item,i)=><article key={i}><small>Админ · {item.at}</small>{item.text}</article>)}
    </>}
    {panel==='Действия' && <>
     <p>Доступ · {date(info.until)}<br/>Трафик · {info.used} из {info.limit}</p>
     <button className="case-choice" onClick={()=>show('Подключения')}>Подключения · {info.active} из {info.devices.length} онлайн</button>
     {info.until && <button className="case-choice" onClick={()=>show('Продлить доступ')}>Продлить доступ</button>}
     <button className="case-choice" onClick={()=>insert(templates[2][1])}>Вставить инструкцию</button>
     <button className="case-choice" onClick={()=>insert(templates[4][1])}>Вставить ссылку на демопортал</button>
     <a className="case-choice" href={'#/users/'+id} onClick={()=>modal.current.close()}>Профиль абонента <ArrowUpRight size={14}/></a>
    </>}
    {panel==='Продлить доступ' && <>
     <p>Текущий срок · {date(info.until)}</p>
     <select aria-label="Срок продления" value={days} onChange={e=>setDays(Number(e.target.value))}>{[7,14,30,90].map(n=><option key={n} value={n}>{n} дней</option>)}</select>
     <button className="case-save" onClick={()=>{desk.extend(id,days);changed();show('Действия');setFeedback('Доступ продлён в демо')}}>Продлить на {days} дней</button>
    </>}
    {panel==='Подключения' && (info.devices.length?info.devices.map((d,i)=><article key={i}><strong>{d.name} · {d.active?'Онлайн':'Офлайн'}</strong>{[d.node,d.protocol].filter(Boolean).join(' · ')}</article>):<p>Конфигураций пока нет</p>)}
    {feedback && <p role="status">{feedback}</p>}
   </div>
  </dialog>
 </div>
}
