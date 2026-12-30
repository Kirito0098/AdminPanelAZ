import {useEffect,useRef,useState,useMemo} from 'react'
import {Search,ChevronDown,ChevronUp,FolderOpen,FileText,Copy,Check} from 'lucide-react'

export function FileList({files,labels,meta,active,select,dirty}){
 const [query,search]=useState(''),[mobile,expand]=useState(false)
 const [hidden,hide]=useState({adblock:true,warp:true,dns:true})
 const current=files.find(f=>f.key===active)
 const q=query.trim().toLowerCase()
 const found=files.filter(f=>[f.filename,f.title,labels[meta(f.key).group]].join(' ').toLowerCase().includes(q))
 const list=useRef(null)
 useEffect(()=>{if(!active)return
 const group=meta(active).group
 hide(prev=>({...prev,[group]:false}))
 },[active])
 useEffect(()=>{const root=list.current,el=root?.querySelector('[aria-current=true]')
 if(el&&root&&!q){const a=el.getBoundingClientRect(),b=root.getBoundingClientRect()
 if(a.bottom>b.bottom||a.top<b.top)root.scrollTop+=a.top-b.top-40}
 },[active,q,mobile,hidden])
 return <aside className="fe-list" data-open={mobile}>
 <button className="fe-picker" aria-expanded={mobile} onClick={()=>expand(!mobile)}><FolderOpen size={16}/><span>{current?.title||'Выберите файл'}</span><ChevronDown size={16}/></button>
 <div className="fe-catalog"><div className="fe-caption"><FolderOpen size={16}/>Файлы <small>{files.length}</small></div>
 <label className="fe-search"><Search size={15}/><input aria-label="Поиск файлов" type="search" placeholder="Название или имя файла" value={query} onChange={e=>search(e.target.value)}/></label>
 <div className="fe-scroll" ref={list}>
 {!found.length&&<p>Нет совпадений</p>}
 {Object.entries(labels).map(([key,title])=>{
 const rows=found.filter(f=>meta(f.key).group===key)
 if(!rows.length)return null
 const open=!!q||!hidden[key]
 return <div key={key}><button className="fe-category" disabled={!!q} aria-expanded={open} onClick={()=>hide({...hidden,[key]:open})}><ChevronDown size={14}/>{title}<small>{rows.length}</small></button>
 {open&&rows.map(f=>{const Icon=meta(f.key).icon||FileText
 return <button className="fe-item" key={f.key} aria-current={f.key===active} title={f.filename} onClick={()=>{select(f.key);expand(false);search('')}}>
 <Icon size={15}/><span>{f.title}</span>{dirty&&f.key===active&&<i aria-label="Несохранённые изменения"/>}</button>})}</div>
 })}
 </div></div></aside>
}

export function TextDesk({value,onChange,readOnly,title,placeholder,stats,save}){
 const input=useRef(null),gutter=useRef(null),find=useRef(null)
 const [term,search]=useState(''),[index,move]=useState(-1),[line,locate]=useState(1),[copied,mark]=useState(false)
 const lines=useMemo(()=>value.split('\n'),[value])
 const matches=useMemo(()=>{
 if(!term)return []
 const hits=[],needle=term.toLowerCase(),text=value.toLowerCase()
 for(let at=text.indexOf(needle);at>=0;at=text.indexOf(needle,at+needle.length))hits.push(at)
 return hits
 },[value,term])
 function jump(delta){
 if(!matches.length)return
 const i=index<0?(delta<0?matches.length-1:0):(index+delta+matches.length)%matches.length,at=matches[i],el=input.current
 move(i);el.focus();el.setSelectionRange(at,at+term.length)
 el.scrollTop=Math.max(0,(value.slice(0,at).split('\n').length-1)*24-el.clientHeight/2)
 }
 async function copy(){
 try{await navigator.clipboard.writeText(value);mark(true);setTimeout(()=>mark(false),1400)}
 catch{input.current.focus();input.current.select()}
 }
 return <div className="fe-sheet" onKeyDown={e=>{
 if(e.ctrlKey||e.metaKey){
 if(e.key.toLowerCase()==='f'){e.preventDefault();find.current.focus();find.current.select()}
 if(e.key.toLowerCase()==='s'){e.preventDefault();if(!readOnly)save()}
 }
 if(e.key==='F3'){e.preventDefault();jump(e.shiftKey?-1:1)}
 }}>
 <div className="fe-tools"><label className="fe-search"><Search size={15}/><input type="search" ref={find} value={term} aria-label="Поиск в файле" placeholder="Поиск в файле" onChange={e=>{search(e.target.value);move(-1)}} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();jump(e.shiftKey?-1:1)}}}/></label>
 {term?<><small>{matches.length?Math.max(0,index+1)+' / '+matches.length:'Не найдено'}</small>
 <button aria-label="Предыдущее совпадение" disabled={!matches.length} onClick={()=>jump(-1)}><ChevronUp/></button>
 <button aria-label="Следующее совпадение" disabled={!matches.length} onClick={()=>jump(1)}><ChevronDown/></button></>:<small>{stats}</small>}
 <button aria-label="Копировать содержимое" title="Копировать содержимое" onClick={copy}>{copied?<Check/>:<Copy/>}</button></div>
 <div className="fe-code"><div ref={gutter} aria-hidden>{lines.length<3000?lines.map((_,i)=><span data-current={line===i+1} key={i}>{i+1}</span>):lines.map((_,i)=>i+1).join('\n')}</div>
 <textarea wrap="off" ref={input} spellCheck={false} autoCapitalize="none" autoCorrect="off" aria-label={'Содержимое списка «'+title+'»'} value={value} onChange={e=>{onChange(e.target.value);move(-1)}} readOnly={readOnly} placeholder={placeholder}
 onScroll={e=>gutter.current.scrollTop=e.currentTarget.scrollTop} onSelect={e=>locate(value.slice(0,e.currentTarget.selectionStart).split('\n').length)}/></div>
 </div>
}
export function TransferSummary({result}){
 return <div className="fe-results">
 <h3>{result.message}</h3>
 <p>Источник · {result.source_node_name} · Выбрано файлов · {result.files.length}</p>
 <div className="fe-totals"><span>Успешно <b>{result.nodes_success}</b></span><span>Ошибки <b>{result.nodes_failed}</b></span><span>Пропущено <b>{result.nodes_skipped}</b></span></div>
 {result.per_node.map(r=><section key={r.node_id}>
 <div><b>{r.node_name||'Узел '+r.node_id}</b><span data-state={r.status}>{{success:'Готово',failed:'Ошибка',skipped:'Пропущено'}[r.status]}</span></div>
 <small>Записано файлов · {r.transferred_files?.length??0}</small>
 {r.error&&<p>{r.error}</p>}{r.failed?.map(f=><p key={f.file}>{f.file} · {f.error}</p>)}
 {r.doall_output&&<p>{r.doall_output}</p>}
 </section>)}</div>
}
