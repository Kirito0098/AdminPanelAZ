import {useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {History,ArrowLeft,ChevronRight,Search,X} from 'lucide-react'

const book=window.care.incidents
const status=r=>r.end?'Решён':r.owner?'В работе':'Новый'
const stamp=at=>new Date(at).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
function elapsed(r){
 const min=Math.floor(((r.end??Date.now())-r.start)/60000)
 if(!min)return 'меньше минуты'
 return (min>=60?Math.floor(min/60)+' ч ':'')+(min%60)+' мин'
}
function Badge({row}){
 return <span className="ij-status" data-status={status(row)}>{status(row)}</span>
}

export function IncidentButton({hit,open}){
 const row=book.forHit(hit)
 if(!row)return null
 return <button className="ij-link" onClick={()=>open(row)} title="Открыть инцидент">
  №{row.id} · {status(row)}{row.owner?' · '+row.owner:''}<ChevronRight size={13}/>
 </button>
}
export function JournalButton({open}){
 const pending=book.rows.filter(r=>!r.end).length
 return <button className="ij-open" onClick={()=>open(null)}><History size={15}/>Журнал инцидентов{pending>0&&' · '+pending}</button>
}

function Details({row}){
 const [note,setNote]=useState('')
 const change=(action,value='')=>book.change(row,action,value)
 return <div className="ij-detail">
  <div className="ij-line"><Badge row={row}/><span>{row.node}{row.client?' · '+row.client:''}</span></div>
  <h2>{row.title}</h2><p>{row.detail}</p>
  <dl>{[['Начало',stamp(row.start)],[row.end?'Решён':'Статус',row.end?stamp(row.end):status(row)],[row.end?'До решения':'Прошло',elapsed(row)]].map(([label,value])=>
   <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  <div className="ij-actions">
   <label>Ответственный
    <select aria-label="Ответственный" value={row.owner} disabled={!!row.end} onChange={e=>change('assign',e.target.value)}>
     <option disabled value="">Не назначен</option>
     {book.owners.map(o=><option key={o}>{o}</option>)}
    </select>
   </label>
   {row.end?<button onClick={()=>change('reopen')}>Открыть снова</button>:<>
    {!row.owner&&<button onClick={()=>change('assign','admin')}>Взять в работу</button>}
    <button className="ij-primary" onClick={()=>change('resolve')}>Отметить решённым</button>
   </>}
  </div>
  <h3>История</h3>
  <ol>{row.events.map((e,i)=><li key={i}><time>{stamp(e.at)}</time>{e.text}</li>)}</ol>
  <form onSubmit={e=>{e.preventDefault();change('note',note);setNote('')}}>
   <input placeholder="Добавить комментарий" aria-label="Комментарий" value={note} maxLength={500} onChange={e=>setNote(e.target.value)}/>
   <button disabled={!note.trim()}>Добавить</button>
  </form>
 </div>
}

function Journal({initial,close}){
 const ref=useRef(null)
 const [row,pick]=useState(initial)
 const [filter,setFilter]=useState('Все')
 const [query,search]=useState('')
 const [,tick]=useState(0)
 useEffect(()=>{
  const el=ref.current
  el.showModal()
  const timer=setInterval(()=>tick(v=>v+1),15000)
  return ()=>{clearInterval(timer);el.close()}
 },[])
 const items=book.rows.filter(r=>(filter==='Все'||status(r)===filter)&&
  [r.node,r.client,r.title,r.owner,'№'+r.id].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
 return createPortal(<dialog className="ij" ref={ref} aria-label="Журнал инцидентов" onCancel={close}
  onClick={e=>{if(e.target===ref.current)close()}}>
  <section>
   <header>{row?<button aria-label="Все инциденты" onClick={()=>pick(null)}><ArrowLeft size={18}/></button>:<History size={19}/>}
    {row?'Инцидент №'+row.id:'Журнал инцидентов'}
    <button aria-label="Закрыть журнал" onClick={close}><X size={19}/></button>
   </header>
   {row?<Details row={row}/>:<>
    <div className="ij-tools">
     <label><Search size={16}/><input type="search" aria-label="Поиск инцидентов" placeholder="Узел, клиент, номер или ответственный" value={query} onChange={e=>search(e.target.value)}/></label>
     <select aria-label="Статус инцидента" value={filter} onChange={e=>setFilter(e.target.value)}>
      {['Все','Новый','В работе','Решён'].map(v=><option key={v} value={v}>{v==='Все'?'Все статусы':v}</option>)}
     </select>
    </div>
    <div className="ij-list">{items.map(r=><button key={r.id} onClick={()=>pick(r)}>
     <div><small>№{r.id} · {r.node} · {stamp(r.start)}</small><b>{r.title}</b>{r.client&&<small>{r.client}</small>}</div>
     <div><Badge row={r}/><small>{r.owner||'Не назначен'} · {elapsed(r)}</small></div>
     <ChevronRight size={16}/>
    </button>)}
    {!items.length&&<p>Совпадений нет. Измените запрос или статус.</p>}
    </div>
   </>}
   <footer>Демо · история хранится до перезагрузки страницы</footer>
  </section>
 </dialog>,document.body)
}
export function IncidentJournal({initial,close}){
 return initial===undefined?null:<Journal initial={initial} close={close}/>
}
