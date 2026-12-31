import {useEffect} from 'react'
import {useLocation} from 'react-router-dom'

// Relay uses HashRouter. Two sections of the same file have the same pathname.
const question='Есть несохранённые изменения. Уйти без сохранения?'
export function useUnsavedGuard(dirty:boolean){
 const route=useLocation()
 useEffect(()=>{
  if(!dirty)return
  const original=location.href
  const entry=history.state
  const unload=(event:BeforeUnloadEvent)=>event.preventDefault()
  const click=(event:MouseEvent)=>{
   if(event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return
   const link=event.target instanceof Element?event.target.closest('a'):null
   if(!link?.href||link.target==='_blank'||link.hasAttribute('download'))return
   const url=new URL(link.href,original)
   if(url.origin!==location.origin||url.href===original||url.pathname!==location.pathname)return
   if(window.confirm(question))return
   event.preventDefault()
   event.stopImmediatePropagation()
  }
  const pop=(event:PopStateEvent)=>{
   if(location.href===original||window.confirm(question))return
   event.stopImmediatePropagation()
   const delta=entry?.idx-event.state?.idx
   if(Number.isInteger(delta)&&delta!==0)history.go(delta)
   else history.replaceState(entry,'',original)
  }
  window.addEventListener('beforeunload',unload)
  window.relayGuardPop=pop
  document.addEventListener('click',click,true)
  return ()=>{
   window.removeEventListener('beforeunload',unload)
   if(window.relayGuardPop===pop)delete window.relayGuardPop
   document.removeEventListener('click',click,true)
  }
 },[dirty,route.key])
}
