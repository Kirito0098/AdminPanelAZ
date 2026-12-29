module.exports=function wizard(source){
 function patch(a,b){
  const next=source.replace(a,()=>b)
  if(next===source)throw Error('HA form changed: '+a)
  source=next
 }
 patch('const [dialogOpen, setDialogOpen]', 'const [step,setStep]=useState(0)\n  const [dialogOpen, setDialogOpen]')
 patch("const primaryOptions = useMemo",`const available=(node,group)=>!groups.some(g=>g.id!==group?.id&&(g.primary_node_id===node.id||g.replica_node_ids.includes(node.id)))
  const free=onlineNodes.filter(n=>available(n,null))
  useEffect(()=>{
   if(dialogOpen&&!editing&&!primaryId&&free.length)setPrimaryId(String(free[0].id))
  },[dialogOpen,editing,primaryId,free])
  const primaryOptions = useMemo`)
 patch("setPrimaryId(onlineNodes[0] ? String(onlineNodes[0].id) : '')","setPrimaryId(free[0]?String(free[0].id):'')")
 source=source.replaceAll('setDialogOpen(true)','setStep(0);setDialogOpen(true)')
 patch('primaryOptions.map((node)', 'primaryOptions.filter(n=>available(n,editing)).map((node)')
 patch('replicaOptions.map((node)','replicaOptions.filter(n=>available(n,editing)).map((node)')
 patch('className="flex max-h-[min(90dvh,40rem)]','className="nx-ha flex max-h-[min(90dvh,40rem)]')
 patch(/<DialogDescription>\s*\{editing\s*\? 'Узлы в сети[\s\S]*?<\/DialogDescription>/,`<DialogDescription>Используйте узлы с одинаковой версией AntiZapret. DNS настраивается отдельно.</DialogDescription>`)
 patch('onSubmit={(e) => void handleSubmit(e)}',`onSubmit={e=>{
              e.preventDefault()
              if(step===0){if(name.trim()&&sharedDomain.trim()&&!domainInvalid)setStep(1);return}
              if(step===1){if(primaryId&&replicaIds.length)setStep(2);return}
              void handleSubmit(e)
            }}`)
 patch('<div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">',`<div className="nx-steps">{['Домены','Узлы','Проверка'].map((t,i)=><span key={t} data-current={step===i} data-done={step>i}>{i+1} · {t}</span>)}</div>
            <div key={step} className="nx-content min-h-0 flex-1 overflow-y-auto px-6 py-4">
             {step===0&&<>`)
 patch(/<div className="grid gap-1.5">\s*<Label>\{HA_PRIMARY\}<\/Label>/,`</div></>}
              {step===1&&<div className="grid gap-3">
               <div className="nx-path">
                <div><small>Основной</small><b>{nodes.find(n=>String(n.id)===primaryId)?.name||'Не выбран'}</b></div>
                <span>→</span>
                <div><small>Резерв</small><b>{nodes.filter(n=>replicaIds.includes(n.id)).map(n=>n.name).join(', ')||'Выберите узел'}</b></div>
               </div>
               {!editing&&free.length<2&&<div className="nx-missing"><p>Для новой группы нужны два свободных VPN-узла в сети. Доступно — {free.length}. Узлы других групп скрыты.</p>
                 <button type="button" onClick={()=>{setDialogOpen(false);window.dispatchEvent(new Event('relay-add-node'))}}>Добавить VPN-узел →</button></div>}
               <div className="grid gap-1.5">
                <Label>{HA_PRIMARY}</Label>`)
 patch('onClick={() => toggleReplica(node.id)}','aria-pressed={replicaIds.includes(node.id)} onClick={() => toggleReplica(node.id)}')
 patch('Авто — правки с основного на реплику','Автоматически')
 patch('Ручной — по кнопке «Синхронизировать»','Вручную')
 patch(/<\/div>\s*<\/div>\s*<DialogFooter className="shrink-0 border-t px-6 py-4">/,`</div>}
              {step===2&&<div className="nx-summary">
                <b>{name}</b>
                <p>OpenVPN · {sharedDomain}</p><p>WireGuard · {sharedDomainWireguard.trim()||sharedDomain}</p>
                <p>Основной узел · {nodes.find(n=>String(n.id)===primaryId)?.name}</p>
                <p>Резерв · {nodes.filter(n=>replicaIds.includes(n.id)).map(n=>n.name).join(', ')}</p>
                <p>Синхронизация · {syncMode==='auto'?'автоматически':'вручную'}</p>
                {!editing&&autoSetup&&<p>Перед копированием на резервный узел потребуется подтверждение.</p>}
              </div>}
            </div>
            <DialogFooter className="shrink-0 border-t px-6 py-4">
             {step>0&&<Button type="button" variant="outline" onClick={()=>setStep(step-1)} disabled={submitting}>Назад</Button>}`)
 patch('disabled={submitting || domainInvalid}',"disabled={submitting||domainInvalid||!name.trim()||!sharedDomain.trim()||(step>0&&(!primaryId||!replicaIds.length))}")
 patch("{editing ? 'Сохранить' : 'Создать'}","{step<2?'Далее':editing?'Сохранить':'Создать'}")
 patch('<DialogContent>\n          <DialogHeader>\n            <DialogTitle className="flex items-center gap-2">\n              <Globe','<DialogContent className="nx-dns">\n          <DialogHeader>\n            <DialogTitle className="flex items-center gap-2">\n              <Globe')
 patch('Настройка DNS для {dnsTarget ? formatHaSharedDomains(dnsTarget) : \'\'}','Настройка DNS')
 patch('<div className="space-y-3 py-2">','<div className="nx-records space-y-3 py-2"><strong>{dnsTarget&&formatHaSharedDomains(dnsTarget)}</strong>')
 patch('className="flex items-center justify-between gap-3 rounded-md border p-2"','className="nx-record"')
 patch('const [step,setStep]=useState(0)',`const [step,setStep]=useState(0)
  useEffect(()=>{
   const resume=()=>setDialogOpen(true)
   window.addEventListener('relay-resume-group',resume)
   return ()=>window.removeEventListener('relay-resume-group',resume)
  },[])
`)
 patch('{HA_REPLICA} (мин. 1)','Резервные узлы · минимум один')
 patch('disabled={onlineNodes.length<2}',"disabled={!!groupsError||loading}")
 patch('Для создания группы нужны два VPN-узла в сети.', 'Для новой группы понадобятся два свободных VPN-узла в сети.')
 patch('onlineNodes.length<2&&<small>','free.length<2&&<small>')
 patch('description="Выполним за один шаг всё, что нужно для отказоустойчивости группы: домен, полная копия на реплику и проверка."',`description={setupTarget&&<span className="nx-confirm-path"><b>{setupTarget.primary_node_name}</b> → <b>{setupTarget.replica_node_names.join(', ')}</b><small>{setupTarget.shared_domain} · Полная синхронизация и проверка</small></span>}`)
 patch(/Пишется в <code[^>]*>OPENVPN_HOST<\/code> на всех узлах группы\./,'Общий адрес OpenVPN для всех участников группы.')
 patch(/Пишется в <code[^>]*>WIREGUARD_HOST<\/code>[\s\S]*?\(как один общий домен\)\./,'Оставьте поле пустым, чтобы использовать домен OpenVPN.')

 patch(/Создайте у DNS-провайдера записи для этих доменов[\s\S]*?другой\./,'Для каждого домена добавьте у DNS-провайдера по одной A-записи на каждый публичный IPv4-адрес VPN-узла.')
 patch(/<SettingsAlert variant="info" title="Несколько A-записей[\s\S]*?<\/SettingsAlert>/,`<p className="nx-tip">Проверьте адреса узлов перед публикацией. Для автоматического переключения включите проверку доступности у провайдера DNS. Простого чередования адресов недостаточно.</p>`)
 patch(/Запись доменов в OPENVPN_HOST[\s\S]*?AntiZapret setup\.sh\)\./,'На всех узлах обновятся домены OpenVPN и WireGuard.')
 patch(/На реплике VPN\/crypto удаляются[\s\S]*?без перевыпуска сертификатов\./,'На реплике ключи, сертификаты и конфигурации OpenVPN и WireGuard заменит копия с основного узла. Сертификаты не перевыпускаются.')
 patch('Перезапуск всех служб OpenVPN (openvpn-server@*) на реплике.','На реплике перезапустятся все службы OpenVPN.')
 patch('Текущие клиенты на реплике будут заменены клиентами основного узла:', 'Клиенты, которых заменит копия с основного узла · ')
 return source
}