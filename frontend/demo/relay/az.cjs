// Preserve the production form, dialogs and node guards. Only the demo uses this layout.
module.exports=s=>{
 const cut=(a,b,t)=>{
  const i=s.indexOf(a),j=s.indexOf(b,i)
  if(i<0||j<0)throw Error('AntiZapret layout changed: '+a)
  s=s.slice(0,i)+t+s.slice(j)
 }
 s=s.replace('          setNeedsApply(false);','          setNeedsApply(Boolean(data.needs_apply));')
 .replace('Служба antizapret перезапущена — правила iptables/WARP применены','Демо · смоделирован перезапуск службы AntiZapret')
 .replace('const sections = useMemo(() => groupSchema(schema), [schema]);',`
  const [panel,setPanel]=useState(0)
  const [query,setQuery]=useState('')
  const term=query.trim().toLowerCase()
  const groups=[
   ['Трафик','Маршрутизация трафика','Другие параметры'],
   ['Защита','Безопасность сервера','AdBlock','Очистка списков'],
   ['Подключение','Адреса подключения','Резервные порты','Подсети клиентов'],
   ['Cloudflare WARP','Cloudflare WARP']
  ]
  const sections=groupSchema(schema).map(section=>({
   ...section,fields:section.fields.filter(f=>[section.title,section.title==="Другие параметры"?"Хостинги и CDN":"",f.title,f.env,f.key,f.param_label,f.description].join(' ').toLowerCase().includes(term))
  })).filter(z=>z.fields.length)
  const visible=term?sections.map(x=>x.title):groups[panel].slice(1)
  const describe=(k,v)=>{
   const f=schema.find(x=>x.key===k)
   return f?.type==='flag'?(v==='y'?'Вкл':'Выкл'):f?.options?.find(o=>o.value===v)?.label||v||'Авто'
  }
  `).replace('    if (!section) return null;',`    if (!section) return null;
    if(title==='Другие параметры')section={...section,title:'Хостинги и CDN',description:'Списки могут устареть. Перед применением проверьте их в разделе «Маршрутизация».',icon:Globe}`).replace('const section = sectionsByTitle','let section = sectionsByTitle')
 cut('          <div className="relative overflow-hidden rounded-2xl','          {formStale &&',`
          <div className="az-head">
            <div><h1>AntiZapret</h1><p>{nodeName} · {schema.length} параметров · Включено {enabledFlags} из {schema.filter(f=>["flag","choice"].includes(f.type)).length} опций</p></div>
            <div className="az-tools">
              <input type="search" aria-label="Поиск параметров" placeholder="Название или ключ setup" value={query} onChange={e=>setQuery(e.target.value)}/>
              <Button variant="outline" size="sm" onClick={handleRefresh} disabled={saving||applying||haReplicaReadonly}><RefreshCw size={15}/>Обновить</Button>
              <a href={DOCS.antizapretConfig} target="_blank" rel="noreferrer">Инструкция</a>
            </div>
          </div>
          <div className="az-nav">{groups.map(([name,...titles],i)=>
            <button key={name} aria-pressed={!term&&panel===i} onClick={()=>{setPanel(i);setQuery('')}}>{name}
             {sections.some(x=>titles.includes(x.title)&&x.fields.some(f=>dirtySet.has(f.key)))&&<span> •</span>}</button>)}</div>
`)
 cut('              <p className="w-full text-sm sm:min-w-0','                {dirty ? (\n                  <Button',`
              {dirty?<details className="az-review"><summary>Изменения ({dirtyKeys.length}) · {nodeName}</summary>
              {dirtyKeys.map(k=><p key={k}><b>{schema.find(x=>x.key===k)?.title||k}</b> {describe(k,saved[k])} → {describe(k,draft[k])}</p>)}
              </details>:<p className="text-sm">Сохранено · осталось применить на узле «{nodeName}»</p>}
              <div className="flex gap-2">
                {dirty&&<Button size="sm" variant="outline" disabled={controlsDisabled} onClick={resetDraft}>Сбросить</Button>}
`)
 cut('          <div className="grid gap-5 lg:grid-cols-2','        </>\n      )}',`
          {term&&!visible.length&&<p role="status">Ничего не найдено. <button className="text-primary" onClick={()=>setQuery('')}>Очистить поиск</button></p>}
          <div className={'az-grid '+(visible.length===1?'az-single':'')}>
            {visible.map(title=><div key={title} className={title==='Cloudflare WARP'?'az-warp':''}>{renderSection(title)}</div>)}
          </div>
`)
 return s
}

