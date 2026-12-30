  const dcoDirty=!!state&&state.dco!=='unknown'&&toggleChangeNeeded(dco,state.dco)
  const serverDirty=mtuDirty||mtuInvalid||protocolsDirty||dcoDirty
  useEffect(()=>onChange([dirty,serverDirty]),[dirty,serverDirty,onChange])
  if(loadError)return <section className="ov-card mt-4" role="alert"><header><h2>Настройки узла недоступны</h2></header><div className="ov-pad"><p>{nodeName} · {loadError}</p></div><footer><Button onClick={load}>Повторить загрузку</Button></footer></section>
  if(!state)return <p role="status">Загрузка настроек OpenVPN…</p>
  const toggle=(label,hint,k,checked,locked=false)=><div className="ov-line"><div><strong>{label}</strong><p>{hint}</p></div><Switch aria-label={label} disabled={controlsDisabled||locked} checked={checked} onCheckedChange={v=>setFormField(k,v)}/></div>
  const patch=state.patch.in_use?'Используется':state.patch.custom_binary?'Собран, но не используется':'Штатная сборка'
  const value=v=>v==null?'Нет данных':v?'Вкл':'Выкл'
  const {saved,installed,peers,compatibility:check}=state.review
  const fields=[['mtu_openvpn','MTU OpenVPN'],['mtu_wireguard','MTU WireGuard'],['dco','DCO']]
  const fmt=v=>v==='on'?'Вкл':v==='off'?'Выкл':v==='unknown'?'Неизвестно':v
  const differs=x=>fields.some(([k])=>x[k]!==state[k])
  const drift=peers.some(differs)
  const rows=[[nodeName,state],...peers.map(p=>[p.name,p]),['Выбор панели',saved],...(installed?[['После установки',installed]]:[])]
  const askSnapshot=(source,target,title)=>{
    const affected=[...peers,...(source==='align'?[]:[{...state,name:nodeName}])].filter(x=>fields.some(([k])=>x[k]!==target[k]))
    const vpn=affected.some(x=>x.mtu_openvpn!==target.mtu_openvpn||x.dco!==target.dco)
    confirm({title,description:<div className="ov-review">
      {affected.map(x=><div key={x.name}><strong>{x.name}</strong>{fields.filter(([k])=>x[k]!==target[k]).map(([k,label])=><p key={k}>{label} · {fmt(x[k])} → {fmt(target[k])}</p>)}</div>)}
      <small>Перезапуск · {[vpn&&'OpenVPN',affected.some(x=>x.mtu_wireguard!==target.mtu_wireguard)&&'WireGuard'].filter(Boolean).join(', ')}. Клиенты переподключатся. {source==='align'?'Выбор панели сохранится.':'Панель запомнит новые значения.'}</small>
      {target.dco==='on'&&<p>{compatText}</p>}
    </div>,confirmLabel:'Подтвердить изменения',destructive:true,onConfirm:()=>runAction('snapshot',()=>ovFetch('/openvpn-tuning/snapshot',{method:'PUT',body:JSON.stringify({node:activeNodeId,source})}),'Настройки обновлены')})
  }
  const locked=controlsDisabled||serverDirty||dirty
  const compatText=check?'OpenVPN '+check.version+' · '+(check.driver?'модуль DCO доступен':'модуль недоступен')+'. Только CBC в профиле '+check.legacy.join(', ')+'. Перед включением обновите профиль.':'Нет данных о модуле и профилях. Совместимость не проверена.'
  const comparison=<section className="ov-card ov-wide">
   <details className="ov-compare"><summary><strong>Сравнение и восстановление</strong><span className={drift||differs(saved)?'ov-warn':'ov-ok'}>{drift?'Узлы различаются':differs(saved)?'Есть отличия от панели':'Настройки совпадают'}</span></summary>
   <div className="ov-pad"><p>Сравнение с узлом «{nodeName}». После переустановки можно вернуть сохранённые значения панели или настройки на момент установки.</p>
   <div className="ov-matrix"><div><span>Источник</span>{fields.map(([k,label])=><span key={k}>{label}</span>)}</div>
   {rows.map(([name,data])=><div key={name}><strong>{name}</strong>{fields.map(([k])=><span key={k} className={data[k]!==state[k]?'ov-warn':''}>{fmt(data[k])}</span>)}</div>)}</div>
   {!installed&&<p>Снимок установки отсутствует. Исходные значения неизвестны.</p>}
   {(dirty||serverDirty)&&<p>Сначала примените или сбросьте изменения формы.</p>}</div>
   <footer><Button disabled={locked||!differs(saved)} onClick={()=>askSnapshot('saved',saved,'Вернуть настройки панели?')}>Вернуть настройки панели</Button>
   {drift&&<Button variant="outline" disabled={locked} onClick={()=>askSnapshot('align',state,'Обновить реплики?')}>Как на основном узле</Button>}
   {installed&&<Button variant="outline" disabled={locked||!differs(installed)} onClick={()=>askSnapshot('installed',installed,'Вернуть значения после установки?')}>К значениям установки</Button>}</footer></details>
  </section>

  return <>
    {state.warnings.map(x=><p role="alert" key={x}>{x}</p>)}
    {tab===1?<div className="ov-grid">
     <section className="ov-card"><header><h2>Профили и журналы</h2></header>
      {toggle('Один профиль на нескольких устройствах','Разрешить одновременные подключения с одним сертификатом.','duplicate',duplicate)}
      {toggle('Подробные логи','Записывать события и состояние подключений OpenVPN.','logs',logs)}
      <footer><Button disabled={controlsDisabled||!dirty} onClick={askApply}>Применить</Button>
      <Button variant="outline" disabled={!dirty||controlsDisabled} onClick={()=>syncFromState(state,['toggles'])}>Сбросить</Button></footer>
     </section>
     <section className="ov-card"><header><h2>Панель и узел</h2><span className={state.restore_needed?'ov-warn':'ov-ok'}>{state.restore_needed?'Есть отличия':'Совпадают'}</span></header>
      <div className="ov-diff"><div><span>Параметр</span><span>В панели</span><span>На узле</span></div>
       {['duplicate_cn','logs'].map((k,i)=><div key={k}><strong>{i?'Подробные логи':'Несколько устройств'}</strong><span>{value(state[k+'_desired'])}</span><span><ToggleStateBadge value={state[k]}/></span></div>)}
      </div>
      {state.restore_needed&&<p className="ov-note">После переустановки настройки на диске могут измениться. Восстановление вернёт значения из панели.</p>}
      <footer>{state.restore_needed&&<Button size="sm" disabled={controlsDisabled||dirty} onClick={askRestore}>Вернуть выбор панели</Button>}<Button size="sm" variant="outline" disabled={controlsDisabled||dirty||serverDirty} onClick={load}>Обновить состояние</Button></footer>
     </section>
     <section className="ov-card ov-wide"><header><h2>Конфигурация узла</h2></header>
      <div className="ov-facts">{[['MTU OpenVPN',mtuLabel(state.mtu_openvpn)],['MTU WireGuard',mtuLabel(state.mtu_wireguard)],['DCO',TOGGLE_HINT[state.dco]],['Обновление списков',value(state.update_timer)],['Патч OpenVPN',patch]].map(([k,v])=><div key={k}><p>{k}</p><strong>{v}</strong></div>)}</div>
      <details className="ov-pad"><summary>Файлы конфигурации · {state.confs.length}</summary><p>{state.confs.join(' · ')}</p></details>
     </section>
    </div>:<div className="ov-grid">{comparison}
     <div className="ov-stack">
      <section className="ov-card"><header><h2>Службы узла</h2><span>{state.protocols.filter(x=>x.enabled).length} из {state.protocols.length} включены</span></header>
       {state.protocols.map(({unit,enabled})=><div key={unit} className="ov-line"><div><strong>{unit.replace('openvpn-server@','').replace('antizapret-','AntiZapret · ').replace('vpn-','Полный VPN · ').replace('udp','UDP').replace('tcp','TCP')}</strong><p>{unit}</p></div>
       <Switch aria-label={unit} checked={!!protocols[unit]} disabled={controlsDisabled||enabled==null} onCheckedChange={v=>setFormField('protocols',{...protocols,[unit]:v})}/></div>)}
       <p className="ov-note">При отключении службы её клиенты потеряют соединение. Профили сохранятся.</p>
       <footer><Button disabled={controlsDisabled||!protocolsDirty} onClick={askProtocols}>Применить службы</Button></footer>
      </section>
      <section className="ov-card"><header><h2>DCO в конфигурации</h2><ToggleStateBadge value={state.dco}/></header>
       {toggle('Обработка трафика в ядре',state.dco==='unknown'?'По конфигурации нельзя определить режим DCO. Выберите нужное значение.':'Проверьте совместимость клиентских профилей. CBC не поддерживается.','dco',dco,false)}
       <details className="ov-pad" open={dco}><summary>Совместимость DCO · демо</summary><p>{compatText}</p></details>
       <footer><Button variant="outline" disabled={!toggleChangeNeeded(dco,state.dco)||controlsDisabled} onClick={askDco}>Применить DCO</Button></footer>
      </section>
     </div>
     <div className="ov-stack">
      <section className="ov-card"><header><h2>Размер пакета · MTU</h2><span>1280–1420 байт</span></header>
       <div className="ov-fields">{[['OpenVPN','mtuOpenvpn',mtuOpenvpn],['WireGuard','mtuWireguard',mtuWireguard]].map(([label,k,v])=><label key={k}>{label}<Input value={v} disabled={controlsDisabled} inputMode="numeric" onChange={e=>setFormField(k,e.target.value)}/></label>)}</div>
       <p className="ov-note" role={mtuInvalid?'alert':undefined}>{mtuInvalid?'Введите целое число от 1280 до 1420.':'Значения независимы. Изменённые службы перезапустятся.'}</p>
       <footer><Button variant="outline" disabled={controlsDisabled||!mtuDirty||mtuInvalid} onClick={askMtu}>Применить MTU</Button></footer>
      </section>
      <section className="ov-card"><header><h2>Патч OpenVPN</h2><span>{patch}</span></header>
       <div className="ov-pad">
        <Select disabled={controlsDisabled} value={patchAlgorithm} onValueChange={v=>setFormField('patchAlgorithm',v)}>
         <SelectTrigger aria-label="Вариант патча"><SelectValue/></SelectTrigger>
         <SelectContent>{PATCH_OPTIONS.map(o=><SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}</SelectContent>
        </Select>
        <p>Во время сборки OpenVPN будет недоступен. На рабочем узле операция может занять до 30 минут. В демо сборка имитируется.</p>
        {state.patch.unit_exec&&<p>{state.patch.unit_exec}</p>}{state.patch_output&&<p>{state.patch_output}</p>}
       </div>
       <footer><Button variant="outline" disabled={controlsDisabled} onClick={askPatch}>{patchAlgorithm==='1'?'Снять патч':'Запустить сборку'}</Button></footer>
      </section>
      <Button variant="outline" disabled={controlsDisabled||!serverDirty} onClick={()=>syncFromState(state,ALL_OPENVPN_FORM_SCOPES.filter(x=>x!=='toggles'))}>Сбросить изменения сервера</Button>
     </div>
    </div>}
    <ConfirmDialogHost dialogProps={dialogProps}/>
  </>
}
