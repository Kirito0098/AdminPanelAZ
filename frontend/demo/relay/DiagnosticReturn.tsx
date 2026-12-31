import {useLayoutEffect,useRef} from 'react'
import {useLocation,useNavigationType} from 'react-router-dom'
import {useNode} from '@/context/NodeContext'
import {useNotifications} from '@/context/NotificationContext'

// Keep this mounted across routes so browser Back and the in-page link agree.
export default function DiagnosticReturn(){
 const current=useLocation()
 const previous=useRef(current)
 const kind=useNavigationType()
 const {activeNode,activate}=useNode()
 const {error:notifyError}=useNotifications()
 useLayoutEffect(()=>{
  const from=previous.current
  previous.current=current
  if(kind!=='POP'||from.key===current.key)return
  const old=from.state
  const next=current.state
  // Never undo a manual node change made during the inspection.
  const back=old?.origin?.split('?')[0]===current.pathname&&old.target===activeNode?.id
  const forward=next?.origin?.split('?')[0]===from.pathname&&next.node===activeNode?.id
  const id=back?old.node:forward?next.target:null
  if(id&&id!==activeNode?.id){
   void activate(id).catch(()=>notifyError('Не удалось переключить узел. Проверьте активный сервер.'))
  }
 },[current,kind,activeNode,activate,notifyError])
 return null
}
