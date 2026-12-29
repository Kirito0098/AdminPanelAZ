import {UserPlus, UserRound, Search, Check, ChevronDown, Cable, Shield, Layers, Gauge} from 'lucide-react'
import {Popover, PopoverTrigger, PopoverContent} from '@/components/ui/popover'
import {configOwnerCandidates,formatOwnerLabel} from '@/lib/configOwners'

function OwnerPicker({users,value,change,disabled}){
 const [open,setOpen]=useState(false)
 const [query,search]=useState('')
 const options=useMemo(()=>configOwnerCandidates(users),[users])
 const current=options.find(u=>u.id===value)
 const matches=options.filter(u=>formatOwnerLabel(u).toLowerCase().includes(query.trim().toLowerCase()))
 function choose(u){change(u.id);setOpen(false);search('')}
 return <div>
   <Label htmlFor="createConfigOwner">Владелец</Label>
   <Popover open={open} onOpenChange={v=>{setOpen(v);search('')}} modal>
    <PopoverTrigger asChild>
     <button id="createConfigOwner" type="button" disabled={disabled} className="rc-owner">
      <UserRound size={16}/><span>{current?.username??'Выбрать владельца'}</span><ChevronDown size={16}/>
     </button>
    </PopoverTrigger>
    <PopoverContent className="rc-owners" align="start" aria-label="Выбор владельца">
      <div><Search size={16}/><input autoComplete="off" placeholder="Поиск по логину" aria-label="Поиск владельца" value={query} onChange={e=>search(e.target.value)}
       onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();if(matches.length)choose(matches[0])}
       if(e.key==='ArrowDown'){e.preventDefault();e.currentTarget.parentElement.nextElementSibling.querySelector('button')?.focus()}}}/></div>
      <div onKeyDown={e=>{
        if(e.key==='ArrowDown'||e.key==='ArrowUp'){
          e.preventDefault()
          const target=e.key==='ArrowDown'?e.target.nextElementSibling:e.target.previousElementSibling??e.currentTarget.previousElementSibling.querySelector('input')
          target?.focus()
        }
      }}>
       {!matches.length&&<p>Никого не нашли</p>}
       {matches.map(u=><button type="button" key={u.id} onClick={()=>choose(u)} aria-pressed={u.id===value}>
         <span>{u.username}</span>{u.role==='admin'&&<small>Администратор</small>}{u.id===value&&<Check size={16}/>}
       </button>)}
      </div>
    </PopoverContent>
   </Popover>
 </div>
}
// FORM VIEW
<DialogContent className="relay-create">
 <div className="ra-head">
  <span className="ra-symbol"><UserPlus size={23}/></span>
  <div><div className="ra-title"><DialogTitle>Новый клиент</DialogTitle></div>
   <DialogDescription>Один профиль для выбранных протоколов</DialogDescription></div>
 </div>
 <form noValidate onSubmit={e=>void handleCreate(e)}>
  <div className="rc-scroll">
   <div className="rc-fields">
    <div><Label htmlFor="createClientName">Имя профиля</Label>
     <Input id="createClientName" value={clientName} onChange={e=>setClientName(e.target.value)} placeholder="ivan" disabled={submitting} autoFocus aria-describedby="rc-hint"/>
     <small id="rc-hint">До 32 символов · латиница, цифры, _ и -</small></div>
    {isAdmin&&<OwnerPicker users={panelUsers} value={ownerId} change={setOwnerId} disabled={submitting}/>}
   </div>
   <div><Label htmlFor="createDescription">Описание <small>необязательно</small></Label>
    <Input id="createDescription" value={description} onChange={e=>setDescription(e.target.value)} placeholder="Например, рабочий ноутбук" disabled={submitting}/>
   </div>
   <fieldset><legend>Протоколы <small>можно выбрать несколько</small></legend>
    <div className="rc-options">{availableProtocols.map(type=>{
     const checked=selectedProtocols.includes(type)
     const Icon=type==='openvpn'?Cable:type==='wireguard'?Shield:Layers
     return <button key={type} type="button" disabled={submitting} onClick={()=>toggleProtocol(type)} aria-pressed={checked}>
      <Icon size={19}/><span>{protocolLabel(type)}</span><i>{checked&&<Check size={12} strokeWidth={3}/>}</i>
     </button>
    })}</div>
    {showAwg2MissingHint&&<small>На узле нет AWG 2.0</small>}
    {availableProtocols.length===0&&<p>Нет доступных протоколов на этом узле.</p>}
   </fieldset>
   {isAdmin&&<>
    <div className="rc-fields rc-terms">
     {showOpenVpnOpts&&<div><Label htmlFor="createCertDays">Сертификат OpenVPN</Label>
       <div className="rc-days"><Input id="createCertDays" type="number" min={1} max={3650} value={certDays} onChange={e=>setCertDays(Number(e.target.value))} disabled={submitting}/><span>дн.</span></div></div>}
     {showAwg2Opts&&<div><Label htmlFor="createAwg2Ttl">Срок AWG 2.0</Label>
       <Select value={awg2Ttl} onValueChange={setAwg2Ttl} disabled={submitting}>
        <SelectTrigger id="createAwg2Ttl"><SelectValue/></SelectTrigger>
        <SelectContent>{AWG2_TTL_OPTIONS.map(o=><SelectItem key={o.value} value={o.value}>{({'none':'Без срока','30m':'30 минут','2h':'2 часа','6h':'6 часов','7d':'7 дней'})[o.value]??o.label}</SelectItem>)}</SelectContent>
       </Select></div>}
     <div><Label htmlFor="createAccessUntil">Доступ до</Label>
       <DatePickerField id="createAccessUntil" value={accessUntilDate} onChange={setAccessUntilDate} disabled={submitting} fromDate={panelToday()}/></div>
    </div>
    <div className="rc-limit">
     <label><Gauge size={19}/><span>Лимит трафика<small>Для всех выбранных протоколов</small></span>
      <input type="checkbox" role="switch" aria-label="Лимит трафика" checked={trafficLimitEnabled} onChange={e=>setTrafficLimitEnabled(e.target.checked)} disabled={submitting}/></label>
     {trafficLimitEnabled&&<div className="rc-fields">
      <div><Label htmlFor="createTrafficLimit">Объём</Label>
       <div className="rc-amount"><Input id="createTrafficLimit" type="number" min={0.01} step="any" value={limitValue} onChange={e=>setLimitValue(e.target.value)} disabled={submitting}/>
        <select aria-label="Единица лимита" value={limitUnit} onChange={e=>setLimitUnit(e.target.value)} disabled={submitting}>
         <option value="MB">МБ</option><option value="GB">ГБ</option><option value="TB">ТБ</option>
        </select></div></div>
      <div><Label htmlFor="createTrafficPeriod">Сброс счётчика</Label>
       <select id="createTrafficPeriod" value={limitPeriodDays} onChange={e=>setLimitPeriodDays(e.target.value)} disabled={submitting}>
        <option value="">Без сброса</option><option value="1">Каждый день</option><option value="7">Каждый понедельник</option><option value="30">Каждый месяц</option>
       </select></div>
     </div>}
    </div>
   </>}
  </div>
  <footer>
    <Button type="button" variant="ghost" onClick={closeForm} disabled={submitting}>Отмена</Button>
    <Button type="submit" disabled={submitting||haReplicaReadonly||!selectedProtocols.length}>
     {submitting?<><Loader2 size={16} className="animate-spin"/>Создание…</>:<><Plus size={16}/>{createLabel}</>}
    </Button>
  </footer>
 </form>


