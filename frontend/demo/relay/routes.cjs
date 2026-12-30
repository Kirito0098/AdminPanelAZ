function adapt(name,s){
 const imp="import {DeskHead,RouteDesk,Changes} from 'relay-route-desk'\n"
 if(name==='ConfirmActionDialog')return imp+s.replace('  action,','  data,action,').replace('{description}',"{description}{action==='apply-doall'&&data&&<Changes data={data}/>}")
 const start=s.indexOf('<div className="space-y-5">\n      <HaReplicaBanner')
 const stop=s.indexOf('<PipelineTaskProgress',start)
 if(start<0||stop<0)throw Error('Routing header moved')
 s=s.slice(0,start)+`<div className="rt-page"><HaReplicaBanner/>
 <DeskHead node={activeNode} data={data} auto={autoRefresh} toggle={()=>setAutoRefresh(v=>!v)} refresh={()=>load({manual:true})} sync={()=>setConfirmAction('sync-providers')} apply={applyRouting} busy={pipelineBusy||actionLoading||refreshing} locked={readonly}/>
 `+s.slice(stop)
 return imp+s.replace('<ConfirmActionDialog','<ConfirmActionDialog data={data}')
 .replace(/\{activeTabMeta && \([\s\S]*?\)\}/,'')
 .replace('<PipelineStatusBar',`<RouteDesk data={data} toggle={toggleProvider} locked={readonly||pipelineBusy||actionLoading} go={navigateTab}/>
 <details className="rt-extra"><summary>Статистика, файлы и лимиты OpenVPN</summary><PipelineStatusBar`)
 .replace(/(<RoutingOverviewTab[\s\S]*?\/>)/,'$1</details>')
 .replace('<CidrPipelineTab',`<details className="rt-extra"><summary>Этапы · {workflow.nextAction?.label||'Состояние списков'}</summary><RoutingWorkflowGuide workflow={workflow} pipelineBusy={pipelineBusy} onNavigate={navigateTab}/></details><CidrPipelineTab`)
}


module.exports=(name,s)=>{
 const cut=(start,end,newText)=>{
  const a=s.indexOf(start),b=s.indexOf(end,a)
  if(a<0||b<0)throw Error(name+' binding '+start)
  return s.slice(0,a)+newText+s.slice(b)
 }
 if(name==='ProvidersTab')return cut('{showApplySection && (','<div className="flex flex-wrap gap-1.5">','')
 if(name==='RoutingSettingsTab')return cut('<div className="space-y-6">','<CidrScheduleCard />','<div className="rt-schedule">')
 if(name==='AnalysisTab')return s.replace('<StatusPanel title="Анализ лога DPI checker"', '<details className="rt-extra"><summary>Формат лога и обозначения DPI checker</summary><StatusPanel title="Анализ лога DPI checker"').replace('</StatusPanel>\n\n      <div className="rounded-xl border bg-card p-4 space-y-3">','</StatusPanel></details>\n\n      <div className="rounded-xl border bg-card p-4 space-y-3">')
 if(name==='CidrPipelineTab')return cut('<div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/30 p-4 text-sm">','<div id={loadStage.id}', '<p className="rt-hint">Загрузка и сборка меняют только данные контроллера. На выбранные узлы файлы попадут при развёртывании.</p>\n')

 return adapt(name,s)
}

