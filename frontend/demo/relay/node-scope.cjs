// Relay only. Hide both header variants without changing NodeContext.
function showNodeSelector(pathname){
 const path=pathname.toLowerCase().replace(/\/+$/,'')
 if(/^\/(users(?:\/[^/]+)?|messages|subscription|telegram|nodes)$/.test(path))return false
 return !/^\/settings(?:\/(personal|users|security|monitoring|panel_notify|vpn_network|modules|updates|panel_ops|tests|support))?$/.test(path)
}

module.exports=(name,s)=>{
 if(name==='SettingsPage'){
  const page=s.replace(/^\s*titleAddon=\{<NodeBadge [^\n]+$/m,'')
   .replaceAll('<HaReplicaBanner />','{activeSection && showNodeSelector("/settings/"+activeSection) && <HaReplicaBanner />}')
  if(page===s)throw Error('Missing settings node context')
  return page+'\n'+showNodeSelector.toString()
 }
 if(name!=='Layout')return s
 const page=s.replace(/<div className="sm:hidden">\s*<NodeSelector compact \/>\s*<\/div>\s*<div className="hidden sm:block">\s*<NodeSelector \/>\s*<\/div>/,block=>'{showNodeSelector(pathname) && <>'+block+'</>}')
 if(page===s)throw Error('Missing header node selectors')
 return page+'\n'+showNodeSelector.toString()
}
module.exports.showNodeSelector=showNodeSelector
