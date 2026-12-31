module.exports=s=>{
 const start=s.indexOf('  if (!sectionParam) {')
 const end=s.indexOf('  const section = activeSection',start)
 const nav=s.indexOf('<div className="flex items-center justify-between gap-3 lg:hidden">',end)
 const render=s.indexOf('{renderSection()}',nav)
 if(start<0||end<0||nav<0||render<0)throw Error('Settings layout changed')
 return "import {Storage} from '../../demo/relay/Storage'; import {useLocation as useRelayLocation} from 'react-router-dom'; import {SettingsDesk,SettingsTitle,readPart} from '../../demo/relay/SettingsDesk';\n"+
 s.slice(0,start).replace('  const { section: sectionParam }','  const relaySearch=useRelayLocation().search\n  const [settingsTerm,setSettingsTerm]=useState("")\n  const { section: sectionParam }')+
 `  if(!sectionParam)return <SettingsDesk key={user?.id} groups={visibleGroups} admin={isAdmin} docs={isAdmin?DOCS.settings:DOCS.profile} term={settingsTerm} set={setSettingsTerm}/>
 `+s.slice(end,nav).replace('const sectionMeta =','const part=readPart(section,relaySearch)\n  const sectionMeta =').replace('<MaintenanceTab settings=', 'part==="storage"?<Storage path={settings?.antizapret_path}/>:<MaintenanceTab key={part} part={part} settings=').replace('<SecurityTab />','<SecurityTab key={part} part={part} delivery={visibleGroups.some(g=>g.items.some(x=>x.id==="config_delivery"))} />').replace('<BackupTab />','<BackupTab key={part} nodeMode={part==="nodeBackup"} />').replace('<ConfigDeliveryTab />','part==="public"&&visibleGroups.some(g=>g.items.some(x=>x.id==="security"))?<SecurityTab part="security" focusPublic delivery/>:<ConfigDeliveryTab key={part} part={part} />')+
 `<div className="sh-detail">
 <SettingsTitle key={part} part={part} groups={visibleGroups} section={section} meta={sectionMeta} scoped={showNodeSelector('/settings/'+section,relaySearch)}/>
 <div className="min-w-0 space-y-4 orientation-compact-settings-section">
 `+s.slice(render)
}
