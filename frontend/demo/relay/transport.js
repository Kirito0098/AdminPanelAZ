// Capture the complete initial fleet, including proxy agents.
seedArchives()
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
 // Only the policy boolean and reset outcome may reach the local account model.
 if(path.startsWith('/security/secrets-rotation/'))b={relay_item:b.secret_id,confirm:b.confirm}
 if(['/security/event-webhooks','/security/audit-stream'].includes(path)&&b.secret)b.relay_configured=true
 const policy=path==='/settings/self-service'&&typeof b.require_password_change==='boolean'?b.require_password_change:null
 const reset=method==='PATCH'&&/^\/users\/\d+$/.test(path)&&!!b.password
 for(const k in b)if(/password|passphrase|secret|token|private_key|api_key/i.test(k))delete b[k]
 if(b.relay_item)b.secret_id=b.relay_item
 if(b.relay_configured)b.relay_secret_set=true
 if(policy!==null)b.require_password_change=policy
 if(reset)b.must_change_password=!!settings.get('/settings/self-service')?.require_password_change
 window.seen.add(method+' '+path)
 if(path==='/settings/restart-service')await new Promise(resolve=>setTimeout(resolve,650))
 const data=api(path,method,b,parsed.searchParams)
 if(data instanceof Response)return data
 if(method!=='GET'&&!/auth|ticket|policies|\/read$/.test(path))record(method,path)
 return Response.json(data)
}
window.WebSocket=class extends EventTarget{
 readyState=0
 constructor(url){
  super()
  if(!url.includes('/server-monitor/ws'))return
  const tick=()=>this.onmessage?.({data:JSON.stringify(api('/server-monitor/metrics','GET',{},new URLSearchParams()))})
  this.start=setTimeout(()=>{this.readyState=1;this.onopen?.();tick();this.timer=setInterval(tick,5000)},100)
 }
 send(){}
 close(){clearTimeout(this.start);clearInterval(this.timer);this.readyState=3}
}
window.open=url=>{
 if(String(url).startsWith(location.href.split('#')[0]+'#/p/'))location.hash=String(url).split('#')[1]
 else notice('Внешний переход отключён в демо')
 return null
}
document.addEventListener('click',e=>{
 const a=e.target.closest('a')
 if(!a?.href||a.getAttribute('href').startsWith('#')||a.download&&a.protocol==='blob:')return
 e.preventDefault()
 if(location.hash.startsWith('#/nodes')&&/github\.com/.test(a.hostname)&&/docs\/|proxy\.sh/.test(a.href)){
  window.dispatchEvent(new CustomEvent('fleet-help',{detail:a.href}));return
 }
 if(/^\/api\/configs\/\d+\/download$/.test(a.getAttribute('href'))){const file=document.createElement('a');file.href=URL.createObjectURL(new Blob(['# Relay demo · без ключей']));file.download='relay-demo.txt';file.click();setTimeout(()=>URL.revokeObjectURL(file.href),1000);return}
 if(a.hostname==='panel.example.test'&&a.pathname.startsWith('/api/public/portal/')&&a.download){
  const file=document.createElement('a')
  file.href=URL.createObjectURL(new Blob(['# Relay · '+a.download+' · без ключей']))
  file.download=a.download+'.txt';file.click()
  setTimeout(()=>URL.revokeObjectURL(file.href),1000)
  return
 }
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
    if(window.watchMode==='fault'){this.dispatchEvent(new Event('error'));return}
    const update=()=>this.onmessage?.(new MessageEvent('message',{data:JSON.stringify(api('/monitoring/overview','GET',{},new URLSearchParams(url.split('?')[1])))}))
    update()
    this.timer=setInterval(update,10000)
   }
  },150)
 }
 close(){clearTimeout(this.start);clearInterval(this.timer);this.readyState=2}
}
