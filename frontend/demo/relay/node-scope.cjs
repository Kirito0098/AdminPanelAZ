// Relay only. Hide both header variants without changing NodeContext.
function showNodeSelector(pathname,search=''){
 const query=new URLSearchParams(search)
 const part=query.get('part')
 const path=pathname.toLowerCase().replace(/\/+$/,'')
 if(path==='/settings')return query.get('scope')==='node'
 if(path==='/settings/maintenance')return !['storage','reboot'].includes(part)
 if(path==='/settings/backup')return part==='nodeBackup'
 if(path==='/settings/config_delivery')return !['public','apps'].includes(part)
 if(/^\/(users(?:\/[^/]+)?|messages|subscription|telegram|nodes)$/.test(path))return false
 return !/^\/settings(?:\/(personal|users|security|monitoring|panel_notify|vpn_network|modules|updates|panel_ops|tests|support))?$/.test(path)
}

module.exports=(name,s)=>{
 if(name==='SettingsPage'){
  const page=s.replace(/^\s*titleAddon=\{<NodeBadge [^\n]+$/m,'')
   .replaceAll('<HaReplicaBanner />','{activeSection && showNodeSelector("/settings/"+activeSection,relaySearch) && <HaReplicaBanner />}')
  if(page===s)throw Error('Missing settings node context')
  return page+'\n'+showNodeSelector.toString()
 }
 if(name!=='Layout')return s
 const page=s.replace('const { pathname } = useLocation()', 'const { pathname, search:relayQuery } = useLocation()')
  .replace('<a href={FEEDBACK_URL}',"{user?.role==='admin'&&<Link to='/settings/support' onClick={onNavigate}>Поддержка проекта</Link>}<a href={FEEDBACK_URL}")
  .replace(/<div className="sm:hidden">\s*<NodeSelector compact \/>\s*<\/div>\s*<div className="hidden sm:block">\s*<NodeSelector \/>\s*<\/div>/,block=>'{showNodeSelector(pathname,relayQuery) && <>'+block+'</>}')
 if(page===s)throw Error('Missing header node selectors')
 return page+'\n'+showNodeSelector.toString()
}
module.exports.showNodeSelector=showNodeSelector
