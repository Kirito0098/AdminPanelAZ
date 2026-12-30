// Layer demo-only feedback over the form without changing the live page or API.
module.exports=s=>{
 const swap=(from,to)=>{
  if(!s.includes(from))throw Error('Missing AntiZapret anchor '+from)
  s=s.replace(from,()=>to)
 }
 const cut=(a,b,t)=>{
  const i=s.indexOf(a),j=s.indexOf(b,i)
  if(i<0||j<0)throw Error('Missing feedback block '+a)
  s=s.slice(0,i)+t+s.slice(j)
 }
 swap('  const [loading, setLoading]',`  const [mode,clearMode]=useScenario()
  const [review,setReview]=useState(false)
  const [feedbackError,setFeedbackError]=useState('')
  const [before,setBefore]=useState(null)
  const [restartKeys,setRestartKeys]=useState([])
  const [report,setReport]=useState([])
  const [loading, setLoading]`)
 swap('          setSchema(data.schema);',`          setBefore(data.before);setReport(data.report||[]);setRestartKeys(data.restart_keys||[])
          setSchema(data.schema);`)
 swap('        setSaved(refreshed.settings);',`        setBefore(refreshed.before)
        setSaved(refreshed.settings);`)
 cut('      success(result.message);','      for (const w of result.warnings', '      setReview(false);setReport([]);\n')
 swap('      notifyError(err instanceof ApiError ? err.message : "Ошибка сохранения настроек");','      setFeedbackError(err.message||"Не удалось сохранить настройки");')
 swap('    setApplying(true);','    const target=loadedNodeId; setApplying(true);')
 swap('          success(resp.message || "Маршрутизация применена");',`          if(loadedNodeIdRef.current!==target)return
          setReport(resp.report||[]);setBefore(null)
          if(mode==='replica')clearMode()`)
 swap('          setNeedsApply(false);\n          if(loadedNodeIdRef.current!==target)return','          if(loadedNodeIdRef.current!==target)return\n          setNeedsApply(false);')
 swap('          notifyError(task?.error || task?.message || message);','          setFeedbackError(task?.error || task?.message || message);')
 swap('      notifyError(\n        err instanceof ApiError ? err.message : "Ошибка применения конфигурации",\n      );','      setFeedbackError(err.message||"Не удалось применить настройки");')
 swap('remoteHostsLoaded={remoteHostsLoaded}','remoteHostsLoaded={remoteHostsLoaded&&mode!=="partial"}')
 cut('  if (loading) {','          <div className="az-head">',`  useEffect(()=>{setReview(false);setApplyOpen(false);setFeedbackError('')},[activeNodeId])
  const base=applyOpen?(before||saved):saved
  const next=applyOpen?saved:draft
  const rows=schema.filter(f=>base[f.key]!==next[f.key]).map(f=>({
   key:f.key,title:f.title||f.key,from:describe(f.key,base[f.key]),to:describe(f.key,next[f.key])
  }))
  const simulate=['loading','offline','empty'].includes(mode)
  const fallback=loading?'loading':loadError?'offline':!schema.length?'empty':simulate?mode:null
  if(fallback)return <AzFallback node={activeNode?.name} mode={fallback} example={simulate} error={loadError} retry={()=>{clearMode();if(loadError||!schema.length)void load()}}/>
  return (
    <div className="space-y-6">
      <HaReplicaBanner />
      <InlineProgressBar active={saving} label="Сохранение настроек…" />
      <InlineProgressBar active={applying} label="Применение настроек…" />
      <>
`)
 swap('          {loadedNodeId!=null&&<AzUpdates',`          {mode==='partial'&&<AzMessage title="Не удалось прочитать адреса OpenVPN" onClose={clearMode}>Поля адресов временно недоступны. Остальные параметры можно менять. <button onClick={clearMode}>Повторить запрос</button></AzMessage>}
          {mode==='replica'&&<AzMessage title="Демо · ошибка на реплике" onClose={clearMode}>{replicas.length&&ha?.sync_mode==='auto'?'Измените параметр, сохраните и примените настройки. Первая реплика не ответит на запрос.':'Выберите HA-группу с автоматической синхронизацией.'}</AzMessage>}
          {!!report.length&&!dirty&&!needsApply&&!formStale&&<AzReport rows={report} primary={loadedNodeId} disabled={controlsDisabled} onChange={setReport}/>}
          {loadedNodeId!=null&&<AzUpdates`)
 swap('onClick={() => void save()}','onClick={()=>{setFeedbackError("");setReview(true)}}')
 swap('onClick={() => setApplyOpen(true)}','onClick={()=>{setFeedbackError("");setApplyOpen(true)}}')
 swap('      )}\n\n      <ConfirmDialogHost','\n      <ConfirmDialogHost')
 cut('      <ConfirmDialog\n        open={applyOpen}', '    </div>\n  );\n}',`      <AzReview open={review||applyOpen} onClose={()=>{setReview(false);setApplyOpen(false)}} rows={rows}
       scope={scope} ha={ha} error={feedbackError} applying={applyOpen} busy={saving||applying}
       restart={!applyOpen&&dirtyKeys.some(k=>restartKeys.includes(k))} disabled={controlsDisabled}
       submit={()=>{setFeedbackError('');if(applyOpen)void apply();else void save()}}/>
`)
 swap('node={activeNode?.name}', 'node={activeNodeHa?.group_name?activeNodeHa.group_name+" · "+activeNode?.name:activeNode?.name}')
 s=s.replaceAll('<SettingsAlert','<AzMessage').replaceAll('</SettingsAlert>','</AzMessage>')
 return 'import {AzReview,AzMessage,AzFallback,AzReport,useScenario} from "relay-az-feedback";'+s
}

