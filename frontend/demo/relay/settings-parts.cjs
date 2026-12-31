// Split the existing forms in Relay only. Fail the build if a source boundary moves.
module.exports=(name,s)=>{
 if(name==='SupportTab')return "export {default} from '../../../demo/relay/ProjectHelp'"
 if(name==='DiagnosticsTabs')return "export {default} from '../../../demo/relay/Diagnostics'"
 if(name==='MaintenanceTab')return "export {default} from '../../../demo/relay/VpnMaintenance'"
 if(name==='UpdatesTab'||name==='PanelOpsTab')return "export {"+name+" as default} from '../../../demo/relay/Service'"
 if(name==='BackupTab')return "export {default} from '../../../demo/relay/Backups'"
 if(name==='ConfigDeliveryTab')return "export {default} from '../../../demo/relay/Delivery'"
 if(name==='RouteResultsPanel'){
  s=s.replace('return publicApiUrl(`/public/route-download/${slug}`)','return `https://panel.example.test/api/public/route-download/${slug}`')
     .replace('Готовые конфиги','Маршруты для роутеров')
     .replace('Файлы с активного узла — скачайте или отправьте клиенту','Файлы активного VPN-узла')
     .replace('${file.line_count} строк','Строк в файле · ${file.line_count}')
     .replace('min-h-[24rem] max-h-[50vh]', 'min-h-[12rem] max-h-[45vh]')
     .replace('max-w-4xl w-[min(90vw,56rem)]','vd-preview')
 }
 return s
}
