// Standalone demo adaptations. Keep the application components untouched.
const imports="import {DeviceIcon,deviceName,DeviceFields} from '../../../demo/relay/device'\n"
const state="const [equipment,setEquipment]=useState({device:'',os:''})\n  "
const fields='<DeviceFields value={equipment} change={setEquipment} disabled={busyAction !== null || haReplicaReadonly}/>'
module.exports=function adapt(name,source){
 function swap(old,next){
   if(!source.includes(old))throw Error(name+' device binding missing: '+old)
   source=source.replace(old,next)
 }
 if(name==='ConfigCardsSection'){
   swap('const [selectedConfigId,',"const [profileFirst,setProfileFirst]=useState(false)\n  const [selectedConfigId,")
   swap('onOpenDetails={() => {',"onOpenDetails={(page) => { setProfileFirst(page==='profile');")
   swap('<ClientActionsDialog','<ClientActionsDialog profileFirst={profileFirst}')
   return source
 }
 if(name==='ConfigCard'){
   swap('traffic&client=${encodeURIComponent(config.client_name)}','traffic&client=${encodeURIComponent(config.client_name)}&protocol=${config.vpn_type}&node=${config.node_id}')
   source="import {Diagnosis} from 'relay-care'\n"+source
   swap('{owner ? (','<Diagnosis config={config} compact/> {owner ? (')
   const tile=source.match(/<span\s+className=\{cn\('flex h-10 w-10 shrink-0[\s\S]*?<TileIcon[^>]+\/>\s*<\/span>/)
   if(!tile)throw Error('Missing card icon')
   swap(tile[0],`<button type="button" className={cn("rd-tile",tile.className)}
     title={(deviceName(config)||protocolText)+" · Изменить устройство"}
     aria-label={"Устройство "+config.client_name+" · "+(deviceName(config)||"не указано")}
     onClick={()=>onOpenDetails("profile")}>
     <DeviceIcon config={config} fallback={TileIcon}/>
   </button>`)
   swap('{protocolText}',"{config.os && <>{config.os} · </>}{protocolText}")
 }
 if(name==='CreateClientDialog'){
   swap('const [clientName,',state+'const [clientName,')
   swap("setClientName('')","setEquipment({device:'',os:''});setClientName('')")
   swap('description: description || undefined,','description: description || undefined,...equipment,')
   swap('<fieldset><legend>Протоколы','<DeviceFields value={equipment} change={setEquipment} disabled={submitting}/><fieldset><legend>Протоколы')
 }
 if(name==='ClientActionsDialog'){
   swap('function ClientActionsDialog({','function ClientActionsDialog({profileFirst,')
   swap('<ActionHeader config={config}', '<ActionHeader config={{...config,...equipment}}')
   swap('<ActionPages policy=', '<ActionPages profileFirst={profileFirst} policy=')
   swap('const [descriptionValue,',state+'const [descriptionValue,')
   swap('const [tagsState,',`useEffect(()=>{if(open)setEquipment({device:config?.device??'',os:config?.os??''})},[open,config?.id,config?.device,config?.os])
   const equipmentChanged=equipment.device!==(config?.device??'')||equipment.os!==(config?.os??'')
   const [tagsState,`)
   swap('if (next === current) return','if (next === current && !equipmentChanged) return')
   swap('updateConfig(config.id, { description: next })','updateConfig(config.id, { description: next,...equipment })')
   swap("next ? 'Описание сохранено' : 'Описание очищено'","'Профиль сохранён'")
   swap("descriptionValue.trim() === (config.description ?? '').trim()","(!equipmentChanged && descriptionValue.trim() === (config.description ?? '').trim())")
   swap('<div className="space-y-4">\n                  {canManageOwn && (','<div className="space-y-4">\n {canManageOwn && '+fields+'}\n {canManageOwn && (')
 }
 return imports+source
}

