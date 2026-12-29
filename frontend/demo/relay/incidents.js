// Session-only incident records. Keep immutable observations separate from live node state.
const incidentBook=(()=>{
 const rows=[],current=new Map()
 const owners=['admin','Анна','Михаил']
 const key=h=>h.id||h.n.id+'/'+h.key
 let sequence=100,previous='normal'
 function create(hit,at){
  const item={id:++sequence,node:hit.n.name,title:hit.title,detail:hit.detail,
   client:hit.x?hit.key:'',start:at,end:null,owner:'',events:[{at,text:'Сигнал зарегистрирован'}]}
  rows.unshift(item)
  return item
 }
 function assign(item,owner,at=Date.now()){
  if(item.end||item.owner===owner||!owners.includes(owner))return
  item.owner=owner
  item.events.push({at,text:'Ответственный · '+owner})
 }
 function resolve(item,reason,at=Date.now()){
  if(item.end)return
  item.end=at
  item.events.push({at,text:reason})
 }
 for(const [index,title,age,duration,owner,note] of [
  [1,'Потеря связи с агентом',1480,18,'Анна','Агент снова отвечает после восстановления сети.'],
  [0,'Высокая нагрузка на CPU',215,32,'Михаил','Завершилось резервное копирование. Загрузка CPU снизилась до 34%.'],
  [2,'WireGuard остановлен',64,9,'admin','Служба запущена. Клиенты снова подключаются.']
 ]){
  const at=+now-age*minute
  const item=create({n:nodes[index],title,detail:note},at)
  assign(item,owner,at+2*minute)
  resolve(item,'Работа восстановлена',at+duration*minute)
 }
 function sync(){
  const mode=window.watchMode
  if(mode==='normal'&&previous!=='normal'){
   for(const item of current.values())resolve(item,'Восстановлен штатный режим демо')
   current.clear()
  }
  previous=mode
  for(const hit of watchIssues()){
   const id=key(hit)
   if(!current.has(id))current.set(id,create(hit,Date.now()))
  }
 }
 window.addEventListener('relay-watch-mode',sync)
 function change(item,action,value){
  if(action==='assign')assign(item,value)
  if(action==='resolve'&&!item.end){
   if(!item.owner)assign(item,'admin')
   resolve(item,'Отмечен как решённый · admin')
  }
  if(action==='reopen'&&item.end){
   item.end=null
   item.events.push({at:Date.now(),text:'Повторно открыт · admin'})
  }
  if(action==='note'&&value.trim())item.events.push({at:Date.now(),text:'admin · '+value.trim()})
  window.dispatchEvent(new Event('relay-review'))
 }
 return {rows,owners,change,sync,forHit:hit=>current.get(key(hit))}
})()
window.care.incidents=incidentBook
