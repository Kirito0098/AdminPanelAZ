// Read console events only. No probes, network requests or changes to routing.
function readCheckerLog(text,providers){
 const rows=new Map()
 const aliases={'AWS':'Amazon','Microsoft/Azure':'Microsoft Azure','Google Cloud':'Google'}
 let skipped=0,done=false
 for(const raw of text.split(/\r\n?|\n/)){
  const line=raw.trim().replace(/\\$/,'').trim()
  if(!line)continue
  if(/INFO:\s*Done\.?$/i.test(line)){done=true;continue}
  const event=line.match(/DPI checking\(#([\w.-]+)\)\/INFO:\s*(alived|tcp 16-20):\s*([a-z_ ]+)/i)
  if(!event){skipped++;continue}
  const id=event[1].toUpperCase(),alive=event[2].toLowerCase()==='alived'
  const value=event[3].trim().toLowerCase().replace(/ +/g,'_')
  if(!(alive?['yes','no','unknown']:['detected','not_detected','possible_detected','unlikely','unknown']).includes(value)){skipped++;continue}
  const name=Object.hasOwn(checkerNames,id)?checkerNames[id]:null
  const provider=providers.find(p=>p.name===(aliases[name]||name))
  const row=rows.get(id)||{node_id:id,checker_provider:name==='Self check'?'Самопроверка':name,file:provider?.filename||null,alive:null,severity:'missing'}
  const ms=line.match(/\breqtime:\s*(\d+(?:\.\d+)?)\s*ms/i)?.[1]??null
  if(alive){row.alive=value;row.alive_ms=ms}
  else{row.severity=value;row.tcp_ms=ms;row.dpi_method=line.match(/\bmethod:\s*(\d+)/i)?.[1]??null}
  rows.set(id,row)
 }
 if(!rows.size)return fault('Не удалось найти строки DPI checking. Вставьте вывод консоли или откройте пример.')
 const nodes=[...rows.values()]
 return {...ok,console_report:true,done,skipped,nodes,recommendations:[],summary:{total_nodes:nodes.length}}
}
