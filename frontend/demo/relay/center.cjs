// Standalone snapshot of the tracked registers and the two maps.
const fs=require('node:fs'),path=require('node:path')
const file=name=>path.resolve(__dirname,name)
const read=name=>fs.readFileSync(file(name),'utf8').replaceAll('\r\n','\n')
const tasks=JSON.parse(read('technical.json'))
const data=JSON.parse(read('center.json'))
const {records,design,inProgress=[],next,links}=data
const pages=read('guide.js').split('const pages=[')[1].split('\n]')[0]
if(!read('../Relay-map.html').includes(pages))throw Error('Сверьте pages в guide.js и Relay-map.html')
const routes=Array.from(pages.split('...Object.entries')[0].matchAll(/\['([^']+)','([^']*)'/g),m=>[m[1],'/'+m[2]])
for(const [,k,v] of pages.matchAll(/(\w+):'([^']+)'/g))routes.push([v,'/settings/'+k])
for(const [,title,path] of pages.split('.map(([k,label])')[1].matchAll(/\['([^']+)','([^']*)'/g))routes.push([title,'/'+path])
const known=new Set(routes.map(r=>r[1]))
if(!routes.length||known.size!==routes.length)throw Error('Список маршрутов')
for(const key of [...design,...inProgress,...(next==null?[]:[next]),...tasks.map(t=>t.route)])if(!known.has(key))throw Error(key)
for(const [route,ids] of Object.entries(links)){
 if(!known.has(route)||ids.some(id=>!tasks.some(t=>t.id===id)))throw Error(route)
}
for(const route of design)if(!links[route]?.length&&!tasks.some(t=>t.route===route))throw Error('Нет задачи '+route)
if(next==null&&design.length!==routes.length)throw Error('Укажите следующий маршрут')
if(new Set(design).size!==design.length||design.includes(next))throw Error('Проверьте этапы дизайна')
const statuses=['К проверке','В работе','В демо','Идея','Отложено','Проверено']
const fields=['status','note']
if(process.argv[2]==='--apply'){
 const patch=JSON.parse(fs.readFileSync(process.argv[3],'utf8'))
 if(patch.version!=='center-1'||!Array.isArray(patch.changes))throw Error('Неверный формат')
 for(const {id,before,after} of patch.changes){
  const r=records.find(r=>r.id===id)
  if(!r)throw Error(id)
  for(const k of fields){
   if(before[k]===after[k])continue
   if(r[k]!==before[k]&&r[k]!==after[k])throw Error('Конфликт '+id+' '+k)
   r[k]=after[k]
  }
 }
}
const components={}
for(const r of records){
 if(!['ui','security','perf','adr','migration','ideas'].includes(r.kind)||!r.ids.length||r.ids.some(id=>!tasks.some(t=>t.id===id))||records.filter(x=>x.id===r.id).length!==1)throw Error(r.id)
 if(!statuses.includes(r.status)||typeof r.note!=='string'||(r.status==='Проверено'&&!r.note.trim()))throw Error(r.id+' · требуется подтверждение')
 if(r.component){
  const p='frontend/src/components/ui/'+r.component+'.tsx'
  if(!fs.existsSync(file('../../../'+p)))throw Error(p)
  components[r.id]=p
 }
}
const json=JSON.stringify({tasks,records,design,inProgress,next,routes,components,statuses,links},null,2).replaceAll('<','\\u003c')
const html=read('center.template.html').replace('/*DATA*/',()=>json)
if(process.argv[2]==='--apply')fs.writeFileSync(file('center.json'),JSON.stringify(data,null,2)+'\n')
fs.writeFileSync(file('../Relay-center.html'),html)
console.log(routes.length+' routes, '+tasks.length+' tasks, '+records.length+' records')
