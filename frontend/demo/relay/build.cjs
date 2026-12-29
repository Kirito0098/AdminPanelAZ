const fs=require('fs'),es=require('esbuild'),path=require('path')
// Demo inputs live outside production src. Keep virtual paths for relative imports.
function reference(x){
 const rel=path.relative(path.resolve('src'),path.resolve(x))
 if(rel.startsWith('..')||path.isAbsolute(rel))return null
 const file=path.join(__dirname,'reference',rel+'.inc')
 return fs.existsSync(file)?file:null
}
const read=x=>fs.readFileSync(reference(x)||x,'utf8')
function font(name){
 // Reuse the two Inter files already embedded in the tracked standalone demo.
 const css=read('demo/Relay.html').split('</style>')[0]
 const data=[...css.matchAll(/data:font\/woff2;base64,([A-Za-z0-9+/=]+)/g)]
 const i=['inter-latin.woff2','inter-cyrillic.woff2'].indexOf(name)
 if(!data[i])throw Error('Missing embedded Inter font: '+name)
 return data[i][1]
}
;(async()=>{
let out=await es.build({entryPoints:['src/main.tsx'],bundle:true,write:false,jsx:'automatic',minify:true,define:{__PANEL_VERSION__:JSON.stringify("2.28.0 · Демо"),'import.meta.env':'{"MODE":"demo","BASE_URL":"/","PROD":true}','process.env.NODE_ENV':'"production"'},loader:{'.css':'empty'},plugins:[{name:'preview',setup(b){
b.onLoad({filter:/(SubscriptionPage|UserAccessSection|UserCard|UserConfigsSection|UserStatsSection|UserTrafficSection|UserAccountSection|UserRightsSection|UserAccessControlSection|CreateUserDialog|UsersPage|SubscriberCard|UsersTable|UsersFilters|UsersBulkBar|AppDialog|usersListPrefs)\.tsx?$/},args=>{
 const name=path.basename(args.path,path.extname(args.path))
 return {loader:"tsx",contents:require("./people.cjs")(name,read(args.path).replaceAll("\r\n","\n"))}
})
b.onLoad({filter:/(Toast|DatePickerField|ConfirmDialog|ConfigCardViewSettings|UnlockCodeCreateDialog|ConfigCard|ConfigCardsSection|CreateClientDialog|ClientActionsDialog)\.tsx$/},args=>{
 const name=path.basename(args.path,'.tsx')
 let source=read(args.path).replaceAll('\r\n','\n')
 if(name==='CreateClientDialog')source=require('./create.cjs')(source,read('demo/relay/create.tsx.inc'))
 if(name==='ClientActionsDialog')source=require('./actions.cjs')(source)
 source=require('./overlays.cjs')(name,source)
 return {loader:'tsx',contents:['ConfigCard','ConfigCardsSection','CreateClientDialog','ClientActionsDialog'].includes(name)?require('./device.cjs')(name,source):source}
})
b.onResolve({filter:/^@\/components\/dashboard\/ClientsStatusStrip$/},()=>({path:path.resolve('src/components/dashboard/ClientsStatusStrip.tsx')}))
b.onLoad({filter:/\.tsx?$/},args=>reference(args.path)?{loader:args.path.endsWith('.tsx')?'tsx':'ts',contents:read(args.path)}:undefined)
b.onLoad({filter:/App\.tsx$/},args=>({loader:'tsx',contents:read(args.path).replaceAll('BrowserRouter','HashRouter')}))}}]})
let css=(await require('postcss')([require('tailwindcss')('./demo/relay/reference/tailwind.cjs'),require('autoprefixer')]).process(read('src/styles/index.css'),{from:'src/styles/index.css'})).css.replace(/url\(['"]?\.\/fonts\/([\w-]+\.woff2)['"]?\)/g,(_,name)=>'url(data:font/woff2;base64,'+font(name)+')')
let script='(()=>{const defaults='+require('../generate.cjs')+';'+['data','model','infra','extra','transport','guide'].map(x=>read('demo/relay/'+x+'.js')).join('\n')+'})();'+out.outputFiles[0].text
fs.writeFileSync(process.argv[2]||'demo/Relay.html',`<!doctype html><html lang="ru" class="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none'"><title>AntiZapret · Демо</title><style>${css}\n${read('demo/relay/base.css')+read('demo/relay/relay.css')+read('demo/relay/actions.css')+read('demo/relay/create.css')+read('demo/relay/device.css')+read('demo/relay/overlays.css')+read('demo/relay/people.css')}</style></head><body><div id="root"></div><script>${script.replace(/<\/script/gi,'<\\/script')}</script></body></html>${read("demo/Clients.html").split("</html>")[1]||""}`)
})()

















