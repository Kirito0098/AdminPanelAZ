import {useState} from 'react'
import {Switch} from '@/components/ui/switch'
import {Button} from '@/components/ui/button'
import {Search} from 'lucide-react'

const groups=['Обнаружено','Не обнаружено','Неоднозначно','Без результата']
const statuses={detected:'Обнаружено',not_detected:'Не обнаружено',unlikely:'Маловероятно',possible_detected:'Возможно',unknown:'Неизвестно',missing:'Нет результата'}
const availability={yes:'Отвечает',no:'Не отвечает',unknown:'Неизвестно'}
const group=n=>({detected:0,not_detected:1,missing:3})[n.severity]??2
const duration=v=>v==null?'':v.replace('.',',')+' мс'

export function DpiReport({controls,result,providers,onNavigateTab}){
 const [active,select]=useState(-1),[query,type]=useState('')
 const rows=result.nodes
 const visible=rows.filter(n=>(active<0||active===group(n))&&[n.node_id,n.checker_provider].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
 const order=[0,2,1,3]
 visible.sort((a,b)=>order[group(a)]-order[group(b)])
 const noReply=rows.filter(n=>n.alive==='no').length
 const counts=new Map()
 for(const n of rows)if(n.file)counts.set(n.file,(counts.get(n.file)||0)+1)
 const matched=rows.filter(n=>n.file).length
 return <section className="dpi-report">
  <header><h3>Результаты TCP 16–20</h3><span>{result.done?'Проверка завершена':'Нет отметки о завершении'}</span></header>
  <div className="dpi-filters">{groups.map((label,i)=><button type="button" key={label} aria-pressed={i===active} onClick={()=>select(active===i?-1:i)}>
   <span><i data-tone={i}/>{label}</span><b>{rows.filter(n=>group(n)===i).length}</b>
  </button>)}</div>
  <p>Узлов без ответа — {noReply}. Если строки TCP нет, результат неизвестен. Отсутствие ответа само по себе не подтверждает DPI.</p>
  {result.skipped>0&&<p role="status">Нераспознанных строк — {result.skipped}. Они не вошли в отчёт.</p>}
  <div className="dpi-actions">
   <div><strong>Списки на узле · {controls.node}</strong>
    <p>{controls.readonly?'Только просмотр. Управление доступно на основном узле.':'Переключатель меняет весь список провайдера. Маршруты изменятся после подтверждения.'}</p>
   </div>
   {!controls.readonly&&<Button variant="outline" type="button" disabled={controls.locked} onClick={controls.apply}>Проверить и применить</Button>}
  </div>
  <div className="dpi-data">
   <div className="dpi-tools"><button type="button" aria-pressed={active<0&&!query} onClick={()=>{select(-1);type('')}}>Все узлы · {rows.length}</button>
    <label><Search size={15}/><input aria-label="Поиск по узлам" placeholder="ID узла или провайдер" value={query} onChange={e=>type(e.target.value)}/></label>
    <span aria-live="polite">Показано {visible.length} из {rows.length}</span></div>
   <div className="dpi-row dpi-head"><span>Узел и провайдер</span><span>Доступность</span><span>TCP 16–20</span><span>Список провайдера</span></div>
   {visible.map(n=>{
    const provider=providers.find(p=>p.filename===n.file)
    return <article className="dpi-row" key={n.node_id}>
     <div><b>{n.node_id}</b><small>{n.checker_provider||'Провайдер неизвестен'}</small></div>
     <div><span className="dpi-mobile">Доступность</span>{availability[n.alive]||'Нет данных'}<small>{duration(n.alive_ms)}</small></div>
     <div><span className="dpi-mobile">TCP 16–20</span><i data-tone={group(n)}/>{statuses[n.severity]}<small>{n.dpi_method?'Метод '+n.dpi_method+' ':''}{duration(n.tcp_ms)}</small></div>
     <div className="dpi-control">
      {provider?<><div>
       <span>{provider.name}</span>
       <small>{!provider.has_source&&!provider.enabled?'Нет файла на узле':provider.enabled?'Включён':'Выключен'}</small>
       {counts.get(n.file)>1&&<small>Строк в отчёте · {counts.get(n.file)}</small>}
      </div>
      <Switch aria-label={'Список '+provider.name+' для '+n.node_id} checked={provider.enabled}
       disabled={controls.locked||(!provider.enabled&&!provider.has_source)}
       onCheckedChange={enabled=>controls.toggle(provider.filename,enabled,provider.name)}/>
      </>:<small>{n.checker_provider==='Самопроверка'?'Список не требуется':'Нет в каталоге'}</small>}
     </div>
    </article>
   })}
   {!visible.length&&<p>Совпадений нет. Нажмите «Все узлы», чтобы сбросить фильтры.</p>}
   <footer>Сопоставлено со списками — {matched} из {rows.length}.
    {onNavigateTab&&<button type="button" onClick={()=>onNavigateTab('providers')}>К провайдерам →</button>}
   </footer>
  </div>
 </section>
}
