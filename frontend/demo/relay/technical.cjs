// Run from any directory. The working ledger is technical.json.
const fs=require('node:fs'),path=require('node:path')
const file=name=>path.join(__dirname,name)
const tasks=JSON.parse(fs.readFileSync(file('technical.json'),'utf8'))
const options={priority:['P0','P1','P2'],implementation:['Запланировано','В работе','Реализовано','Отложено'],verification:['Не проверено','На проверке','Есть замечания','Проверено']}
function validate(t){
 for(const [k,list] of Object.entries(options))if(!list.includes(t[k]))throw Error(t.id+' '+k)
 if(typeof t.note!=='string'||t.verification==='Проверено'&&(t.implementation!=='Реализовано'||!t.note.trim()))throw Error(t.id+' · укажите реализацию и результат проверки')
}
if(process.argv[2]==='--apply'){
 const patch=JSON.parse(fs.readFileSync(process.argv[3],'utf8'))
 if(patch.version!==1||!Array.isArray(patch.changes))throw Error('Неверный формат')
 for(const change of patch.changes){
  const t=tasks.find(t=>t.id===change.id)
  if(!t)throw Error(change.id)
  for(const k of [...Object.keys(options),'note']){
   if(change.after[k]===change.before[k])continue
   if(t[k]!==change.before[k]&&t[k]!==change.after[k])throw Error('Конфликт '+t.id+' '+k)
   t[k]=change.after[k]
  }
 }
}
const seen=new Set()
function visit(t){
 if(!t||seen.has(t.id))throw Error('Проверьте зависимости '+[...seen])
 seen.add(t.id)
 if(t.depends!=='—')for(const id of t.depends.split(' '))visit(tasks.find(x=>x.id===id))
 seen.delete(t.id)
}
for(const t of tasks){
 validate(t);visit(t)
 if(tasks.filter(x=>x.id===t.id).length!==1||!/^\/[\w/?=&-]*$/.test(t.route))throw Error(t.id)
 for(const src of t.sources.split(' '))if(!fs.existsSync(file('../../../'+src)))throw Error(src)
}
const html=fs.readFileSync(file('technical.template.html'),'utf8').replace('/*DATA*/',()=>JSON.stringify({tasks,options},null,2).replaceAll('<','\\u003c'))
if(process.argv[2]==='--apply')fs.writeFileSync(file('technical.json'),JSON.stringify(tasks,null,2)+'\n')
fs.writeFileSync(file('../Relay-tech.html'),html)
console.log(tasks.length+' tasks')
