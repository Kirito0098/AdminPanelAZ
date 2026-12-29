// Standalone presentation bindings. Keep the original handlers and confirmation rules.
module.exports=(name,src)=>{
 let code=src
 function edit(old,next){
   if(!code.includes(old))throw Error(name+' markup changed near '+old)
   code=code.replace(old,next)
 }
 function days(id,value,set,renew='false'){
   const at=code.indexOf('id="'+id+'"')
   const end=code.indexOf('/>',at)
   if(at<0||end<0)throw Error('Missing input '+id)
   code=code.slice(0,end+2)+'<Days value={'+value+'} set={'+set+'} renew={'+renew+'}/>'+code.slice(end+2)
 }
 switch(name){
 case 'ConfirmDialog':
   edit("<DialogContent className={cn('max-w-lg', className)}>",'<DialogContent data-danger={destructive||undefined} className={cn("rx-confirm max-w-lg",className)}>')
   edit('{Icon && <Icon className="h-5 w-5 shrink-0 text-muted-foreground" />}','{Icon?<Icon/>:document.body.hasAttribute(\'data-clients\')?<PromptMark title={String(title)} danger={destructive}/>:null}')
   break
 case 'ClientActionsDialog':
   code=code.replaceAll('<DialogTitle>{promptTitle}', '<DialogTitle><PromptMark title={promptTitle}/>{promptTitle}')
   edit('<DialogTitle>Продлить сертификат','<DialogTitle><PromptMark title="Сертификат"/>Продлить сертификат')
   edit('<DialogTitle>Срок действия истёк','<DialogTitle><PromptMark title="Срок"/>Срок действия истёк')
   edit('Значение (дни, 1–3650)','Срок в днях · от 1 до 3650')
   edit('Срок действия (дни, 1–3650)','Срок в днях · от 1 до 3650')
   edit('Период (опционально)','Сброс счётчика')
   edit('<option value="">Всё время</option>','<option value="">Без сброса</option>')
   days('actionDays','numberValue','setNumberValue')
   days('renewDays','renewDays','v=>{setRenewDays(v);const day=new Date();day.setDate(day.getDate()+Number(v));setRenewDate(localDay(day))}','true')
   edit('</select>\n              </div>','</select>\n              </div><div className="rx-days">{[10,50,100,250].map(n=><button type="button" key={n} aria-pressed={Number(limitValue)===n&&limitUnit==="GB"} onClick={()=>{setLimitValue(String(n));setLimitUnit("GB")}}>{n} ГБ</button>)}</div>')
   break
 case 'ConfigCardsSection':
   days('blockDays','blockDays','setBlockDays')
   days('bulkDays','bulkDays','setBulkDays',"bulkAction==='renew_cert'")
   code=code.replaceAll('onClick={() => openBulkAction(action)}','data-bulk={action} onClick={() => openBulkAction(action)}').replace(/(onClick=\{\(\) => openBulkAction\(action\)\}\s*>\s*)\{label\}/g,'$1<BulkIcon action={action}/>{label}')
   edit('Выбрано: {selectedCount}','Выбрано <b>{selectedCount}</b>')
   edit('<ul className="max-h-40','<ul className="rx-targets max-h-40')
   edit('<span className="font-mono">{c.client_name}</span> · {protocolLabel(c.vpn_type)}','<span>{c.client_name}</span><small>{protocolLabel(c.vpn_type)}</small>')
   break
 case 'UnlockCodeCreateDialog':
   edit('className="max-h-[92dvh] max-w-lg overflow-y-auto"','className="rx-key max-h-[92dvh] max-w-lg overflow-y-auto"')
   days('unlock-grant-days','grantDays','setGrantDays','true')
   code="import RelayDate from '@/components/ui/DatePickerField'\n"+code
   code=code.replace(/<Input\s+id="unlock-code-expires"[\s\S]*?\/>/,'<RelayDate id="unlock-code-expires" fromDate={new Date()} value={codeExpiresAt} onChange={setCodeExpiresAt}/>')
   code=code.replace(/>\s*Single\s*<\/Button>/,'>Одноразовый</Button>').replace(/>\s*Multi\s*<\/Button>/,'>Многоразовый</Button>')
   edit('Срок жизни кода','Код действует до')
   edit('Клиенты (опционально)','Клиенты')
   edit('Ключ привязан к профилю клиента: при активации продлевается общий срок по всем протоколам профиля.','Ключ продлит доступ по всем протоколам выбранного профиля.')
   const start=code.indexOf('{profileBound && (',code.indexOf('htmlFor="unlock-client-search"'))
   const search=code.indexOf('<Input',start)
   const end=code.indexOf('</div>\n          )}\n\n          {!boundUser && !profileBound',search)
   if(start<0||search<0||end<0)throw Error('Missing key client picker')
   code=code.slice(0,start)+'<details className="rx-picker"><summary>Выбрать клиентов</summary>'+code.slice(search,end)+'</details>'+code.slice(end)

   edit('Создание ключа продления','Ключ продления')
   break
 case 'ConfigCardViewSettings':
   edit('className="w-72 p-3">','className="rx-settings w-72 p-3"><div className="rx-heading"><SlidersHorizontal size={17}/>Настройки карточек<button type="button" onClick={()=>onChange(DEFAULT_CONFIG_CARD_VIEW_PREFS)}>Сбросить</button></div>')
   edit('mb-3 max-h-48 space-y-2 overflow-y-auto pr-1','rx-visibility')
   edit('«По умолчанию» — цвет панели. Остальные и свой цвет меняют кнопку «Подключить» на карточках.','Цвет применяется к кнопке «Подключить».')
   break
 case 'DatePickerField':
   edit('className="w-[300px] p-2"','className="rx-calendar w-[300px] p-2"')
   edit('<Calendar\n',`{document.body.hasAttribute('data-clients')&&<div className="rx-days">{[7,30,90].map(days=>{
     const day=new Date();day.setDate(day.getDate()+days)
     return <button key={days} type="button" disabled={!!fromDate&&day<fromDate} onClick={()=>choose(formatLocalDate(day))}>+{days} дн.</button>
   })}</div>}<Calendar\n`)
   break
 case 'Toast':
   edit('role="alert"','role="alert" data-relay-toast={toast.type}')
   break
 }
 return "import {Days,PromptMark,BulkIcon} from '../../../demo/relay/overlays'\nimport {formatLocalDate as localDay} from '@/lib/trafficPeriod'\n"+code
}


