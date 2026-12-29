// Replace presentation only in the standalone bundle, preserving action callbacks and guards.
module.exports=function(source){
  function replaceRange(start,end,markup){
    const from=source.indexOf(start),to=source.indexOf(end,from+start.length)
    if(from<0||to<0)throw Error('ClientActionsDialog markup changed near '+start)
    source=source.slice(0,from)+markup+source.slice(to)
  }
  replaceRange('function ActionButton(', 'function ProfileSection(', '')
  replaceRange('<DialogContent className="flex max-h-', '{(canManageOwn ||', `
        <DialogContent className="relay-actions" onOpenAutoFocus={event=>{
          const tab=event.currentTarget.querySelector('[role=tab][data-state=active]')
          if(tab){event.preventDefault();tab.focus({preventScroll:true})}
        }}>
          <ActionHeader config={config} protocol={protocolLabel(tab)} status={status} node={policyNodeName} missing={policyMissing}/>
          <ActionPages policy={policy} until={policyMissing?'—':policy?.access_until?formatDate(policy.access_until):'Без срока'}>
            `)
  const end=source.indexOf('</DialogContent>',source.indexOf('<ActionPages'))
  const closing=source.lastIndexOf('</div>',end)
  if(end<0||closing<source.indexOf('<ActionPages'))throw Error('Missing client dialog footer')
  source=source.slice(0,closing)+'</ActionPages>'+source.slice(end)
  return "import {ActionHeader,ActionPages,Command as ActionButton} from '../../../demo/relay/actions'\n"+
    source.replaceAll('className="max-w-sm"','className="relay-prompt max-w-sm"')
    .replace('Описание видно на карточке. Владелец определяет, кто видит конфиг в своём списке.','Описание отображается на карточке клиента.')
    .replace('Новому владельцу перейдут все протоколы этого имени, срок и блокировки станут как у него.','При смене владельца все протоколы клиента получат срок и ограничения нового владельца.')
}

