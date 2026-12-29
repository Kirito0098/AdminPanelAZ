window.seen=new Set()
window.fetch=async(url,opt={})=>{
 const parsed=new URL(String(url),'https://demo.invalid')
 const path=parsed.pathname.replace(/^.*?\/api(?=\/)/,'')
 const method=opt.method||'GET'
 let b={}
 if(opt.body instanceof FormData){
  const file=opt.body.get('file')
  if(path==='/configs/import'&&file&&file.size<1048576)b.file=await file.text()
 }else if(opt.body){
  try{b=JSON.parse(opt.body)??{}}catch{}
 }
 for(const k in b)if(/password|secret|token|private_key|api_key/i.test(k))delete b[k]
 window.seen.add(method+' '+path)
 const data=api(path,method,b,parsed.searchParams)
 if(data instanceof Response)return data
 if(method!=='GET'&&!/auth|ticket|policies|\/read$/.test(path))record(method,path)
 return Response.json(data)
}
window.WebSocket=class extends EventTarget{close(){}send(){}readyState=0}
window.open=url=>{
 if(String(url).startsWith(location.href.split('#')[0]+'#/p/'))location.hash=String(url).split('#')[1]
 else notice('Внешний переход отключён в демо')
 return null
}
document.addEventListener('click',e=>{
 const a=e.target.closest('a')
 if(!a?.href||a.getAttribute('href').startsWith('#')||a.download&&a.protocol==='blob:')return
 e.preventDefault()
 if(/^\/api\/configs\/\d+\/download$/.test(a.getAttribute('href'))){const file=document.createElement('a');file.href=URL.createObjectURL(new Blob(['# Relay demo · без ключей']));file.download='relay-demo.txt';file.click();setTimeout(()=>URL.revokeObjectURL(file.href),1000);return}
 if(a.href.startsWith(location.href.split('#')[0]+'#/p/'))location.hash=a.hash
 else notice('Внешний переход отключён в демо')
},true)
window.addEventListener('error',e=>console.error(e.message))

window.EventSource=class extends EventTarget{
 constructor(url){
  super()
  this.readyState=0
  this.start=setTimeout(()=>{
   this.readyState=1
   this.dispatchEvent(new Event('open'))
   if(url.includes('/monitoring/stream')){
    const update=()=>this.onmessage?.(new MessageEvent('message',{data:JSON.stringify(api('/monitoring/overview','GET',{},new URLSearchParams()))}))
    update()
    this.timer=setInterval(update,10000)
   }
  },150)
 }
 close(){clearTimeout(this.start);clearInterval(this.timer);this.readyState=2}
}

