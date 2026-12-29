// Apply demo-only UI changes to the shared panel components.
module.exports=function(source){
 function change(from,to){

  const result=source.replace(from,()=>to)
  if(result===source)throw Error('Relay messages: '+from)
  source=result
 }
 if(source.includes('await getMessageUnreadCount()')){
  change(/void tick\(\)\s+const timer = window.setInterval\(\(\) => void tick\(\), 60_000\)\s+return \(\) => \{/, `void tick()
    window.addEventListener('relay-read',tick)
    const timer = window.setInterval(() => void tick(), 60_000)
    return () => {
      window.removeEventListener('relay-read',tick)`)
  return source
 }
 if(source.includes('THREADS_PAGE_SIZE')){
  source=source.replace('карточку абонента → «Сообщения»','карточку абонента и нажмите «Переписка с абонентом»')
  change('const [searchParams,','useCaseRefresh()\n  const [searchParams,')
  change("import { getMessageThreads }","import { getMessageThreads as listThreads }")
  change('const filterKey = JSON.stringify([query, unreadOnly])',`const [stage,setStage]=useState('')
  const filterKey = JSON.stringify([query,unreadOnly,stage])
  const getMessageThreads=useCallback(async params=>{
    if(!stage)return listThreads(params)
    const all=await listThreads({...params,limit:MAX_THREADS_LIMIT})
    return all.filter(t=>String(window.relayDesk.ticket(t.user_id).status)===stage).slice(0,params.limit)
  },[stage])`)
  change("const filterActive = query !== '' || unreadOnly","const filterActive = stage!=='' || query !== '' || unreadOnly")
  change('const resetFilters = () => {',"const resetFilters = () => {setStage('');")
  change('const selected = useMemo(',`useEffect(()=>{
    const refresh=()=>{if(stage)void load(true)}
    window.addEventListener('relay-status',refresh)
    return ()=>window.removeEventListener('relay-status',refresh)
  },[stage,load])
  const selected = useMemo(`)
  // A direct link can point beyond the first batch of conversations.
  change('const selected = useMemo(',`useEffect(()=>{
    if(!hasSelected || firstLoad || threadSnapshot?.user_id===selectedId || threads.some(t=>t.user_id===selectedId))return
    let current=true
    listThreads({limit:MAX_THREADS_LIMIT}).then(rows=>{
      if(current)setThreadSnapshot(rows.find(t=>t.user_id===selectedId)??null)
    }).catch(()=>{if(current)setError('Не удалось открыть диалог')})
    return ()=>{current=false}
  },[selectedId,firstLoad,threads,threadSnapshot,hasSelected])
  const selected = useMemo(`)
  change(/<div className="flex h-\[calc[\s\S]*?<aside/, `<div className="mail">
    <div className="mail-frame">
      <aside`)
  change(/<div className="flex items-center gap-2">\s*<Input[\s\S]*?<div className="min-h-0 flex-1 space-y-1[^>]*>/,`
    <div className="mail-tools">
      <section className="case-filter"><h1>Обращения</h1>
       <select aria-label="Фильтр по статусу" value={stage} onChange={e=>setStage(e.target.value)}>
         <option value="">Все статусы</option>
         {stages.map((s,i)=><option key={s} value={i}>{s}</option>)}
       </select>
      </section>
      <label><Search size={16}/><input value={search} onChange={e=>setSearch(e.target.value)}
        placeholder="Поиск по логину" aria-label="Поиск по логину"/>
        {search && <button aria-label="Очистить поиск" onClick={()=>setSearch('')}><X size={15}/></button>}
      </label>
      <div>{['Все','Непрочитанные'].map((name,i)=>
        <button key={name} aria-pressed={unreadOnly===!!i} onClick={()=>setUnreadOnly(!!i)}>{name}</button>)}</div>
    </div>
    <div className="mail-list">`)
  change(/className=\{cn\(\s*'flex w-full flex-col[\s\S]*?<\/button>/,`className="mail-row" aria-current={thread.user_id===selectedId}>
      <Face name={thread.username}/>
      <strong>{thread.username}</strong><Stage id={thread.user_id}/><time>{formatRelative(thread.last_at)}</time>
      <span>{thread.last_direction==='out'?'Админ: ':''}{thread.last_text}</span>
      {!!thread.unread_count && <b>{thread.unread_count}</b>}
    </button>`)
  change(/<div className="flex items-center gap-2">(?=\s*<Button\s+type="button"\s+size="sm"\s+variant="ghost")/,'<div className="mail-head">')
  change('<MessageSquare size={16} aria-hidden />','{selected && <Face name={selected.username}/>}')
  change(/\{selected.username\}(?=\s*<\/Link>)/, '{selected.username}<ArrowUpRight size={14}/>')
  change(/<\/div>\s*\{firstLoad && !selected/, `{selected && <CaseHead id={selectedId}/>}</div>
              {firstLoad && !selected`)
  change(/<EmptyState\s+icon=\{MessageSquare\}\s+title="Выберите диалог"[\s\S]*?\/>/,`<div className="mail-start">
    <MessagesSquare size={38} strokeWidth={1.5}/>
    <h2>Выберите диалог</h2>
    <p>Здесь появится переписка с абонентом.</p>
    {threads.some(t=>t.unread_count>0) && <button onClick={()=>openThread(threads.find(t=>t.unread_count>0)!.user_id)}>Открыть первое непрочитанное <ArrowRight size={15}/></button>}
  </div>`)
  return source+`
 import {stages,Stage,CaseHead,useCaseRefresh} from '../../demo/relay/Support'
 import {Search,X,ArrowUpRight,MessagesSquare,ArrowRight} from 'lucide-react'
 function Face({name}){
   const hue=[22,169,215,265,342,44][Array.from(name).reduce((n,c)=>n+c.charCodeAt(0),0)%6]
   return <i aria-hidden className="mail-face" style={{'--h':hue}}>{name.slice(0,2).toUpperCase()}</i>
 }`
 }
 change('const text = draft.trim()', 'const text = draft.trim() || ticket.attachment?.name')
 change('disabled={busy || !draft.trim()}', 'disabled={busy || (!draft.trim() && !ticket.attachment)}')
 change('const result = await sendUserMessage(userId, text)',`const result = await sendUserMessage(userId, text)
      ticket.sent.set(result.message.id,{quote:ticket.quote,attachment:ticket.attachment})
      ticket.attachment=null
      ticket.quote=null`)
 change('<p className="whitespace-pre-wrap break-words">{message.text}</p>','<Letter id={userId} message={message}/>')
 change('const [draft,','useCaseRefresh()\n  const ticket=window.relayDesk.ticket(userId)\n  const [simulate,setSimulate]=useState(false)\n  const [draft,')
 change('const result = await sendUserMessage',`if(simulate){setSimulate(false);setError('Сбой отправки в демо. Текст сохранён.');return}
      const result = await sendUserMessage`)
 change('bottomRef.current?.scrollIntoView({ block: \'end\' })',`const box=bottomRef.current?.parentElement
    if(box) box.scrollTop=box.scrollHeight
    if(box?.closest('[role=tabpanel]') && lastMessageId) box.parentElement.scrollIntoView({block:'nearest'})`)
 change(/<div className="flex min-h-0 flex-1 flex-col gap-2">\s*<div className="min-h-\[12rem\][^>]*>/,`<div className="mail-chat flex min-h-0 flex-1 flex-col">
    <div className="mail-log">`)
 change("'max-w-[80%] rounded-lg border px-3 py-2 text-sm'", "message.direction==='out'?'mail-bubble sent':'mail-bubble'")
 change('{message.attachment_url && (',"{message.attachment_url==='demo:network'?<NetworkShot/>:message.attachment_url && (")
 change('<div className="flex flex-col gap-1">','<div className="mail-compose"><Tools key={userId} id={userId} draft={draft} setDraft={setDraft} busy={busy} max={REPLY_MAX_LEN}/>')
 change("{busy ? 'Отправка…' : 'Отправить'}",`<SendHorizontal size={17}/><span>{busy?'Отправка…':error && draft?'Повторить':'Отправить'}</span>`)
 change('value={draft}','value={draft} disabled={busy}')
 change("if (event.key === 'Enter' && !event.shiftKey)", "if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing)")
 change('{draft.length > 3800 && (',`<div className="mail-tip"><span>Shift + Enter · новая строка</span>
   <button type="button" aria-pressed={simulate} onClick={()=>setSimulate(!simulate)}>{simulate?'Сбой при отправке · отменить':'Демо · проверить сбой'}</button></div>
   {draft.length > 3800 && (`)
 return source+`
 import {Tools,Letter,useCaseRefresh} from '../../../demo/relay/Support'
 import {SendHorizontal,WifiOff} from 'lucide-react'
 function NetworkShot(){
  const ref=useRef(null)
  const shot=<span className="mail-shot"><WifiOff/><strong>Нет соединения</strong>Сеть недоступна</span>
  return <><button className="mail-thumb" aria-label="Открыть снимок экрана" onClick={()=>ref.current.showModal()}>{shot}</button>
    <dialog className="mail-preview" ref={ref} aria-label="Снимок экрана" onClick={()=>ref.current.close()}>{shot}<button>Закрыть</button></dialog></>
 }`
}
