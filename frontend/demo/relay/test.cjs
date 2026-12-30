// Run from frontend with Node 20+ after building the demo.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const html=fs.readFileSync(process.argv[2]||'demo/Relay.html','utf8')
const source=html.split('<script>')[1].split('})();')[0]
const win={addEventListener(){}}
new Function('window','document','location',source+'window.detectSignals=detectSignals;window.haScenario=setHaScenario;})();')(win,{addEventListener(){}},{href:'file:///demo/Relay.html'})
let calls=0
async function api(url,body,method=body?'POST':'GET',status=200){
 const response=await win.fetch('/api'+url,{method,body:body instanceof FormData?body:JSON.stringify(body)})
 assert.equal(response.status,status,url)
 calls++
 return response.json()
}
;(async()=>{
 // Normal logouts, duplicate IPs and sparse history are not evidence of anomalies.
 const at=1800000
 const drops=Array.from({length:4},()=>({end:at-1000,cause:'reset'}))
 const active=['a','a','b'].map(ip=>({ip,start:at-1000}))
 const sessions=[...drops,...active,{end:at},{end:at-900000,cause:'reset'}]
 const hours=Array(7).fill(100*2**20)
 for(const series of [[...hours,511*2**20],[...hours.slice(1),2**30],Array(8).fill(2**30)]){
  assert.deepEqual(win.detectSignals({sessions,hours:series},at),[])
 }
 const hits=win.detectSignals({sessions:[...sessions,{cause:'reset',end:at},{ip:'c',start:at}],hours:[...hours,512*2**20]},at)
 assert.deepEqual(hits.map(h=>h.kind),['drops','volume','ips'])
 win.watchMode='signals'
 const alerts=win.care.issues()
 assert.equal(alerts.length,3)
 for(const hit of alerts){
  assert.equal(win.care.check(hit.x).signals[0].id,hit.id)
 }
 win.watchMode='normal'
 for(const [id,nodes,protocols] of [[2,2,2],[3,1,2],[4,2,1]]){
  const example=await api('/users/'+id+'/provisioning')
  assert.equal(example.desired.node_ids.length,nodes)
  assert.equal(example.desired.desired_protocols.length,protocols)
  assert.equal(example.configs.length,1)
  const entries=example.configs[0].nodes
  assert.equal(entries.length,nodes*protocols)
  for(const node of example.desired.node_ids)for(const proto of example.desired.desired_protocols)
   assert.ok(entries.some(c=>c.node_id===node&&c.vpn_type===proto))
 }
 // A repeated snapshot must not restart the clock or lose the assigned owner.
 const book=win.care.incidents
 win.watchMode='fault'
 book.sync()
 const first=book.forHit(win.care.issues()[0])
 const size=book.rows.length
 book.sync()
 assert.equal(book.rows.length,size)
 assert.equal(book.forHit(win.care.issues()[0]),first)
 win.watchMode='empty'
 book.sync()
 assert.equal(first.end,null)
 win.watchMode='normal'
 book.sync()
 assert.ok(first.end>=first.start)
 win.watchMode='fault'
 book.sync()
 const repeated=book.forHit(win.care.issues()[0])
 assert.notEqual(repeated.id,first.id)
 assert.ok(book.rows.includes(first))
 win.watchMode='normal'
 book.sync()
 win.watchMode='fault'
 const proxies=(await api('/nodes')).filter(n=>n.node_kind==='proxy')
 for(const proxy of proxies){
  const status=await api('/nodes/'+proxy.id+'/proxy/status')
  assert.equal(status.destination_ip,proxy.destination_ip)
 }
 const sshExample={transport:'ssh',ssh_private_key:'demo',ssh_passphrase:'demo'}
 const preflight=await api('/nodes/2/transport/preflight',sshExample)
 assert.equal(preflight.requires_host_key_confirmation,true)
 const ssh=await api('/nodes/2/transport',{...sshExample,ssh_host_key_fingerprint:preflight.ssh_host_key_fingerprint},'PATCH')
 assert.equal(ssh.ssh_key_configured,true)
 assert.equal('ssh_private_key' in ssh||'ssh_passphrase' in ssh,false)
 await api('/nodes/2/transport',{transport:'mtls'},'PATCH')
 const remote='/nodes/1/remote-hosts'
 const otherVpn=await api('/nodes/2/remote-hosts')
 const change={hosts:['vpn.example.test','192.0.2.74'],apply_to_wireguard:true}
 await api(remote,change,'PUT')
 await api(remote,{hosts:['a.test','A.test']},'PUT',400)
 await api('/nodes/3/remote-hosts',change,'PUT',409)
 assert.deepEqual(await api(remote),{node_id:1,...change})
 assert.deepEqual(await api('/nodes/2/remote-hosts'),otherVpn)
 assert.deepEqual(await api(remote+'/allow-first',{}),{added:true,host:change.hosts[0]})
 assert.equal((await api(remote+'/allow-first',{})).added,false)
 const [group]=await api('/nodes/sync-groups')
 assert.deepEqual(group.members.map(m=>m.role),['primary','replica'])
 const verify=()=>api('/nodes/sync-groups/'+group.id+'/verify',{})
 assert.equal((await verify()).ready,false)
 assert.equal((await api('/nodes/3/activate',{})).ha.role,'replica')
 assert.equal((await api('/nodes/1/activate',{})).ha.role,'primary')
 const roll=await api('/nodes/update-roll',{node_ids:[1,2,2,3]})
 const summary=(await api('/tasks/'+roll.task_id)).result
 assert.deepEqual(summary.succeeded.map(r=>r.node_id),[2])
 assert.deepEqual(summary.failed.map(r=>r.node_id),[3])
 win.watchMode='normal'
 assert.equal((await verify()).ready,true)
 win.haScenario('ha-error')
 const mismatch=await verify()
 assert.equal(mismatch.ready,false)
 assert.equal(mismatch.replicas[0].online,true)
 assert.equal(mismatch.replicas[0].mismatches[0].kind,'antizapret_settings')
 const failure=win.fleet.events[0]
 await api('/nodes/sync-groups/'+group.id+'/retry-settings',{})
 assert.equal((await verify()).ready,true)
 assert.equal(failure.report[1].result,'error')
 const data={client_name:'test',vpn_type:'openvpn',owner_id:2}
 const x=await api('/configs',data)
 await api('/configs',data,'POST',409)
 assert.equal((await api('/configs/'+x.id,{description:'updated'},'PATCH')).description,'updated')

 const other=await api('/configs',{...data,vpn_type:'wireguard',device:'server',os:'Linux'})
 assert.equal(other.device,'server')
 await api('/configs/'+x.id,{device:'desktop',os:'Windows'},'PATCH')
 const linked=(await api('/configs')).filter(item=>item.client_name===data.client_name)
 assert.equal(linked.length,2)
 assert.ok(linked.every(item=>item.device==='desktop'&&item.os==='Windows'))
 await api('/configs/'+other.id,null,'DELETE')
 const tag=await api('/config-tags',{name:'test'})
 await api('/config-tags/configs/'+x.id+'/tags',{tag_ids:[tag.id]},'PUT')
 assert.equal((await api('/configs?tag_ids='+tag.id))[0].id,x.id)
 const action=await api('/configs/bulk',{config_ids:[x.id],operation:'block_temp',block_days:3})
 assert.equal((await api('/tasks/'+action.task_id)).status,'completed')
 const policy=async()=> (await api('/client-access/policies',{clients:['test']})).test.openvpn
 assert.equal((await policy()).blocked_days_left,3)
 await api('/client-access/openvpn/unblock',data)
 assert.equal((await policy()).is_blocked,false)
 await api('/client-access/openvpn/set-traffic-limit',{...data,limit_value:5,limit_unit:'GB'})
 assert.equal((await policy()).traffic_limit_bytes,5*2**30)
 await api('/users/2/suspend',{})
 assert.equal((await policy()).is_blocked,true)
 await api('/users/2/resume',{})
 assert.equal((await policy()).is_blocked,false)
 const {user}=await api('/users/provisioned',{username:'relay',client_base_name:'relay',node_ids:[1,2],protocols:['openvpn','wireguard'],config_count:2})
 const card=await api('/users/'+user.id+'/provisioning')
 assert.equal(card.configs.length,2)
 assert.equal(card.configs[0].nodes.length,4)
 await api('/messages/2/read',{})
 await api('/messages/2',{text:'relay'})
 assert.equal((await api('/messages/threads'))[0].last_text,'relay')
 await api('/notifications/read',{})
 assert.equal((await api('/notifications')).unread_count,0)
 await api('/edit-files/batch',{files:{domains:'demo.invalid'}})
 await api('/nodes/2/activate',{})
 assert.notEqual((await api('/edit-files/domains')).content,'demo.invalid')
 await api('/nodes/1/activate',{})
 assert.equal((await api('/edit-files/domains')).content,'demo.invalid')
 await api('/settings/telegram',{notify_enabled:true},'PATCH')
 assert.equal((await api('/settings/telegram')).notify_enabled,true)
 assert.equal((await api('/warper/health')).active,true)
 assert.ok((await api('/warper/traffic?period=today')).data.period_tx>0)
 await api('/warper/domains/text',{text:'ams.example.test'},'PUT')
 await api('/nodes/3/activate',{})
 assert.equal((await api('/warper/health')).active,false)
 assert.equal((await api('/warper/traffic?period=today')).data.period_tx,0)
 assert.notEqual((await api('/warper/domains')).user_text,'ams.example.test')
 await api('/warper/toggle',{enable:true})
 await api('/nodes/2/activate',{})
 assert.equal((await api('/warper/health')).installed,false)
 await api('/warper/toggle',{enable:true},'POST',409)
 await api('/nodes/1/activate',{})
 assert.equal((await api('/warper/domains')).user_text,'ams.example.test')
 await api('/warper/toggle',{enable:false})
 await api('/nodes/3/activate',{})
 assert.equal((await api('/warper/status')).status.active,true)
 assert.equal((await api('/warper/logs')).lines.length,1)
 await api('/nodes/1/activate',{})
 assert.equal((await api('/warper/status')).status.active,false)
 const snap=await api('/backups/create',{})
 await api('/configs/'+x.id,null,'DELETE')
 assert.ok(!(await api('/configs')).some(i=>i.id===x.id))
 await api('/backups/restore',snap)
 assert.ok((await api('/configs')).some(i=>i.id===x.id))
 const form=new FormData()
 form.append('file',new Blob(['client_name,vpn_type\nhello,openvpn\nhello,openvpn']),'test.csv')
 const result=(await api('/configs/import',form)).result
 assert.equal(result.succeeded.length,1)
 assert.equal(result.failed.length,1)
 await api('/traffic/reset',{scope:'all'})
 assert.equal((await api('/traffic/overview')).summary.total_sent,0)
 {
  const db='/routing/cidr-db/'
  const preview=await api(db+'deploy/preview',{all_online:true})
  assert.deepEqual(preview.per_node.map(n=>n.node_id),[1,2])
  for(const action of ['deploy/preview','deploy','rollback']){
   for(const ids of [[],[1,3],[4],[5]])await api(db+action,{target_node_ids:ids},'POST',400)
  }
  assert.equal((await api(db+'deploy',{target_node_ids:[1,2]})).skipped,true)
  assert.equal((await api(db+'status')).runtime_backups.length,0)
  await api('/routing/providers/amazon-ips.txt',{content:'192.0.2.0/25'},'PUT')
  const diff=await api(db+'deploy/preview',{all_online:true})
  assert.equal(diff.per_node[0].total_added,1)
  assert.equal(diff.per_node[0].total_removed,1)
  const sent=await api(db+'deploy',{target_node_ids:[1,2]})
  assert.deepEqual([sent.sentNodes,sent.sentFiles],[1,1])
  assert.equal((await api(db+'deploy',{target_node_ids:[1,2]})).skipped,true)
  const [backup]=(await api(db+'status')).runtime_backups
  await api(db+'rollback',{target_node_ids:[1,2],backup_stamp:backup.stamp})
  await api('/routing/providers/amazon-ips.txt',{content:'198.51.100.0/24'},'PUT')
  const before=await api('/routing/overview')
  assert.deepEqual(Object.fromEntries(['cdn','cloud','hosting','custom'].map(k=>[k,before.providers.filter(p=>p.category===k).length])),{cdn:4,cloud:4,hosting:4,custom:1})
  assert.equal(before.active.length,2)
  await api('/routing/providers/'+before.providers[0].filename,{content:'192.0.2.0/33'},'PUT',422)
  await api('/routing/sync',{})
  assert.deepEqual((await api('/routing/overview')).active,before.active)
  await api('/routing/apply',{})
  const after=await api('/routing/overview')
  assert.equal(after.active.length,before.active.length)
  assert.ok(after.active.includes('198.51.100.0/24')&&!before.active.includes('198.51.100.0/24'))
  await api('/routing/cidr-db/schedule',{hour:7},'PATCH')
  assert.equal((await api('/routing/cidr-db/schedule')).hour,7)
 }
 {
  const db='/routing/cidr-db/', file='custom-ips.txt', manual=db+'providers/'+file+'/custom'
  const sample=fs.readFileSync(require('path').join(__dirname,'dpi-example.txt'),'utf8').trim()
  const analyze=dpi_log_text=>api(db+'analyze-dpi',{dpi_log_text})
  const result=await analyze(sample.split(/\r?\n/).join('\\\r\n'))
  assert.equal(result.nodes.length,36)
  assert.ok(result.done && !result.skipped)
  assert.deepEqual(['detected','not_detected','unlikely','missing'].map(k=>result.nodes.filter(n=>n.severity===k).length),[2,16,1,17])
  assert.equal(result.nodes.filter(n=>n.alive==='no').length,17)
  assert.deepEqual(result.nodes.filter(n=>n.severity==='detected').map(n=>n.node_id),['SE.AKM-01','US.FTBVM-01'])
  assert.equal(result.nodes.find(n=>n.node_id==='SE.AKM-01').file,'akamai-ips.txt')
  assert.equal(result.nodes.find(n=>n.node_id==='US.FTBVM-01').file,null)
  const part=await analyze('DPI checking(#XX.X-01)/INFO: tcp 16-20: not detected\nDPI checking(#XX.X-01)/INFO: alived: unknown\nignored')
  assert.equal(part.nodes[0].severity,'not_detected')
  assert.equal(part.nodes[0].alive,'unknown')
  assert.equal(part.skipped,1)
  assert.equal(part.done,false)
  await api(db+'analyze-dpi',{dpi_log_text:'invalid'},'POST',400)
  await api(manual,{cidrs_text:'192.0.2.0/33'},'POST',400)
  await api(manual,{cidrs_text:'192.0.2.0/26',asns:['AS64512']})
  assert.deepEqual((await api(manual)).asns,[64512])
  const status=()=>api(db+'status'), targets={target_node_ids:[1],selected_files:[file]}
  assert.equal((await status()).providers[file].cidr_count,2)
  await api(db+'generate',{regions:[file],action:'estimate'})
  assert.equal((await status()).compile_artifacts[file].cidr_count,1)
  await api(db+'generate',{regions:[file]})
  assert.equal((await status()).compile_artifacts[file].cidr_count,2)
  const files=(await api(db+'deploy/preview',targets)).per_node[0].files
  assert.equal(files.length,1)
  assert.equal(files[0].diff.added,1)
  await api(db+'deploy',targets)
  const current=()=>api('/routing/providers/'+file)
  assert.equal((await current()).cidr_count,2)
  const [backup]=(await status()).runtime_backups
  assert.deepEqual(backup.files,[file])
  await api(db+'rollback',{...targets,backup_stamp:backup.stamp})
  assert.equal((await current()).cidr_count,1)
  await api(manual+'/remove',{cidrs:['192.0.2.0/26'],asns:[64512]})
  assert.deepEqual((await api(manual)).cidrs,[])
  const totalNetworks=(await status()).total_cidrs
  assert.ok(totalNetworks>13)
  await api(db+'clear',{selected_files:[file]})
  assert.equal((await status()).total_cidrs,totalNetworks-1)
  await api(db+'generate',{regions:[file]},'POST',400)
  await api(db+'refresh',{selected_files:[file]})
  assert.equal((await status()).total_cidrs,totalNetworks)
  await api(db+'clear',{})
  assert.equal((await status()).total_cidrs,0)
  await api(db+'refresh',{})
  assert.equal((await status()).total_cidrs,totalNetworks)
 }
 {
  const db='/routing/cidr-db/',path=db+'schedule',manual=db+'providers/custom-ips.txt/custom'
  assert.equal((await api(path)).source,'github')
  await api(path,{source:'local'},'PATCH',400)
  const updated=await api(path,{enabled:true,refresh_time:'06:20',retry:false},'PATCH')
  assert.deepEqual([updated.hour,updated.minute,updated.retry],[6,20,false])
  await api(manual,{cidrs_text:'192.0.2.0/26',asns:['AS64512']})
  const existing=await api(manual)
  const active=(await api('/routing/overview')).active
  const info=await api(db+'snapshot/check',{})
  assert.notEqual(info.installed.version,info.latest.version)
  await api(db+'snapshot/check',{simulate_failure:true},'POST',503)
  assert.equal((await api(db+'snapshot/info')).installed.version,info.installed.version)
  await api(db+'snapshot/download',{})
  assert.equal((await api(db+'snapshot/download',{})).skipped,true)
  assert.equal((await api(db+'snapshot/info')).installed.version,info.latest.version)
  assert.equal((await api(db+'status')).last_refresh_triggered_by,'GitHub · демо')
  assert.deepEqual(await api(manual),existing)
  assert.deepEqual((await api('/routing/overview')).active,active)
  await api(db+'refresh',{selected_files:['amazon-ips.txt']})
  assert.equal((await api(db+'status')).last_refresh_triggered_by,'Сервер · вручную')
  assert.equal((await api(path)).source,'github')
 }
 {
  const path='/routing/antizapret-settings', initial=await api(path)
  assert.equal(initial.schema.length,37)
  assert.deepEqual(initial.schema.map(f=>f.key).sort(),Object.keys(initial.settings).sort())
  await api(path,{telegram_include:'n',WARP_MTU:'999'},'PUT',400)
  await api(path,{VPN_WARP:'9'},'PUT',400)
  await api(path,{openvpn_host:'https://demo.invalid'},'PUT',400)
  assert.deepEqual((await api(path)).settings,initial.settings)
  const saved=await api(path,{WARP_MTU:'1400'},'PUT')
  assert.ok(saved.antizapret_restarted && saved.needs_apply)
  assert.equal((await api(path)).settings.WARP_MTU,'1400')
  await api('/routing/apply',{})
  assert.equal((await api(path)).needs_apply,false)
 }
 {
  const d='/dns-servers',a='/dns-aaaa',before=await api(d)
  assert.equal(before.antizapret_options.length,6)
  await api(d,{antizapret:7,vpn:2},'PUT',400)
  assert.deepEqual(await api(d),before)
  assert.equal((await api(d,{antizapret:5,vpn:1},'PUT')).applied_vpn_dns,'5')
  assert.equal((await api(d,{antizapret:1,vpn:1},'PUT')).applied_vpn_dns,'2')
  const custom={antizapret:['192.0.2.1','2001:db8::1'],vpn:['192.0.2.2']}
  const body={antizapret:'custom',vpn:'custom',custom}
  const original=await api(d,body,'PUT')
  assert.deepEqual(original.custom,custom)
  for(const list of [[],[''],['10.1.1.256'],['http://dns.test'],['2001:db8::1','2001:db8:0::1']]){
   await api(d,{...body,custom:{antizapret:['192.0.2.20'],vpn:list}},'PUT',400)
  }
  assert.deepEqual(await api(d),original)
  assert.equal((await api(d,{...body,vpn:1},'PUT')).applied_vpn_dns,'custom')
  await api(d,{antizapret:1,vpn:2},'PUT')
  assert.deepEqual((await api(d)).custom,custom)
  await api(a,{target:'vpn',nodata:true},'PUT')
  assert.equal((await api(a)).vpn,'nodata')
  assert.deepEqual((await api(d)).custom,custom)
  await api('/nodes/2/activate',{})
  assert.equal((await api(a)).vpn,'zero')
  assert.deepEqual((await api(d)).custom.vpn,[])
  await api('/nodes/3/activate',{})
  assert.equal((await api(a)).vpn,'nodata')
  await api(d,{antizapret:2,vpn:1},'PUT',409)
  await api('/nodes/1/activate',{})
 }
 {
  const path='/routing/antizapret-settings',start=await api(path)
  win.azScenario='replica'
  await api(path,{ssh_protection:'n'},'PUT')
  await api(path,{WARP_MTU:'1370'},'PUT')
  assert.deepEqual((await api(path)).before,start.settings)
  await api('/routing/apply',{})
  assert.deepEqual((await api(path)).report.map(r=>r.state),['done','failed'])
  await api(path+'/retry',{primary:2,id:3},'POST',409)
  assert.deepEqual((await api(path+'/retry',{primary:1,id:3})).report.map(r=>r.state),['done','done'])
  await api('/nodes/3/activate',{})
  assert.equal((await api(path)).settings.WARP_MTU,'1370')
  await api(path,{WARP_MTU:'1350'},'PUT',409)
  await api('/nodes/1/activate',{})
  win.azScenario='normal'
 }
 {
  const path='/openvpn-tuning',mh='/nodes/1/openvpn-multihome',bg='/openvpn-buffer-guard/'
  const history=await api(bg+'events?node_id=1')
  assert.ok(history.find(x=>x.result==='banned').ban_expires_at)
  for(const once of ['events','settings','journal']){
   await api(bg+'demo',{node_id:1,once})
   if(once==='journal'){
    const check=await api(bg+'scan',{node_id:1})
    assert.equal(check[0].result,'failed')
    assert.ok(check.every(x=>x.manual&&!x.actions.length))
    assert.ok(check[1].result!=='failed')
   }else{
    await api(bg+once+'?node_id=1',undefined,'GET',503)
    await api(bg+once+'?node_id=1')
   }
  }
  const initial=await api(path)
  assert.equal(initial.protocols.length,4)
  assert.equal(initial.review.peers[0].mtu_openvpn,1360)
  const snapshot=(source,node=1,status=200)=>api(path+'/snapshot',{source,node},'PUT',status)
  await snapshot('saved',2,409)
  assert.equal((await snapshot('align')).review.peers[0].mtu_openvpn,1420)
  assert.equal((await snapshot('saved')).mtu_openvpn,1360)
  assert.equal((await snapshot('installed')).review.peers[0].mtu_openvpn,1400)
  assert.equal((await api(mh)).on_disk,false)
  assert.equal((await api(mh,{enabled:true},'PUT')).on_disk,true)
  await api(path+'/mtu',{openvpn:1421},'PUT',400)
  assert.equal((await api(path+'/mtu',{openvpn:1360},'PUT')).mtu_openvpn,1360)
  assert.equal((await api(path+'/dco',{enabled:true},'PUT')).dco,'on')
  assert.equal((await api(path+'/patch',{algorithm:3})).patch.in_use,true)
  assert.equal((await api(path+'/protocols',{units:{'openvpn-server@antizapret-tcp':true}},'PUT')).protocols[1].enabled,true)
  assert.equal((await api(path,{duplicate:true,logs:true},'PUT')).restore_needed,false)
  const g=await api(bg+'settings?node_id=1')
  await api(bg+'settings',{...g,threshold_count:1},'PUT',400)
  await api(bg+'settings',{...g,mode:'kill',threshold_count:80},'PUT')
  assert.ok((await api(bg+'scan',{node_id:1})).every(x=>!x.threshold_exceeded&&!x.actions.length))
  assert.equal((await api(bg+'events?node_id=1'))[0].manual,true)
  await api('/nodes/2/activate',{})
  assert.equal((await api(path)).dco,'unknown')
  assert.equal((await api(path+'/dco',{enabled:true},'PUT')).dco,'on')
  assert.equal((await api(path)).dco,'on')
  await api('/nodes/1/activate',{})
 }
 console.log('Passed',calls,'local requests')
})().catch(err=>{console.error(err);process.exitCode=1})
