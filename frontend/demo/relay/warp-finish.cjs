// Preserve upstream controls. These examples and fault states only exist in the standalone demo.
module.exports=(name,s)=>{
 if(name==='WarperPage')return "import {WarpExamples} from 'relay-warp-checks'\n"+s
 .replace('return <WarpNode key={activeNode?.id}/>','const [revision,restart]=useState(0);return <WarpNode key={activeNode?.id+":"+revision} restart={()=>restart(n=>n+1)}/>')
 .replace('function WarpNode(){','function WarpNode({restart}){')
 .replace(' </div>'+String.fromCharCode(10)+' {health&&!health.installed?null:<WarperAlerts',`<WarpExamples id={activeNodeId} health={health} loading={loading} restart={restart}/></div>
 {health&&!health.installed?null:<WarperAlerts`)
 .replace('<WarperInstallPrompt health={health} activeNode={activeNode} />',`health.missing_components?.length?<section className="wp-card" role="alert">
 <div className="wp-heading"><h3>Установка AZ-WARP не завершена</h3></div>
 <p>На узле «{activeNode?.name}» отсутствуют компоненты. Управление временно недоступно.</p>
 {health.missing_components.map(k=><div key={k} className="wp-line">{({warper_api:'Python API',warper_symlink:'Ссылка на команду warper',warper_bin:'Команда warper'})[k]||k}<span className="wp-caution">Не найдено</span></div>)}
 <Button className="mt-4" variant="outline" onClick={()=>void load()}>Проверить снова</Button></section>:<WarperInstallPrompt health={health} activeNode={activeNode} />`)
 if(name==='WarperHero')return s
 .replace("return { label: 'Не установлен'", "return { label: health.missing_components?.length?'Неполная установка':'Не установлен'")
 .replace("if (!health?.active) return void handleToggle()", "if (!health?.active&&!health?.dns_patch_orphaned) return void handleToggle()")
 .replace('postWarperToggle(!health.active)','postWarperToggle(!health.active&&!health.dns_patch_orphaned)')
 if(name==='WarperAlerts')return s
 .replace('С AZ-WARP 1.5.0 этот запрет\n          снят — обновите node agent панели на узле или отключите встроенный WARP в','Обновите агент панели на узле или проверьте настройки в')
 .replace('AZ-WARP 1.5 совместим с этими режимами —','Оба модуля могут работать совместно,')
 .replace(/Обновление запускала старая версия[^]*?запустите обновление ещё раз\./,'Часть компонентов ещё не установлена. Перейдите в «Настройки» → «Обновления» и нажмите «Завершить обновление».')
 .replace('на вкладке «Настройки».','в разделе «Настройки» → «Обслуживание».')
 .replace(/sing-box остановлен, но DNS-патч[^]*?возвращает патч\./,'Служба sing-box остановлена, а DNS-патч ещё действует. Домены из списков могут не открываться. Для полного отключения снимите патч.')
 .replace(/          <div className="mt-3">\s*<Button[^]*?onClick=\{confirmSwitchOff\}[^]*?<\/div>/,'          Используйте кнопку «Выключить полностью» вверху.')
 if(name==='WarperUpdatesSection')return s.replace('Будет загружена новая версия WARPER с GitHub. Процесс может занять несколько минут.','Демо покажет ход обновления выбранного узла. Файлы с GitHub не загружаются.')
 .replace('Повторный запуск `warper update` уже новой версией доустановит sing-box, модули Python и таймеры.','В демо будет показано завершение установки sing-box, модулей Python и таймеров.')
 if(name==='warper')return s.replace('const {node_id:id}=await getWarperHealth()', 'const {node_id:id,update_pending:pending}=await getWarperHealth()')
 .replace("for(const line of ['Демо", "for(const line of pending?['Демо · продолжение установки','Проверка компонентов','Завершение обновления']:['Демо")
 if(name!=='SettingsTab')return s
 return "import {apiFetch as demoWarpFetch} from '@/api/http'\n"+s
 .replace('  const [group,selectGroup]=useState(0)',`  const [group,selectGroup]=useState(health?.update_pending?3:0)
  const [refusal,setRefusal]=useState('')
  const example=()=>{
    setRefusal('')
    if(modeDraft==='warp')setWarpKeySource('system')
    if(modeDraft==='slave'){setSlaveLink('');setSlaveHost('relay.example.invalid');setSlavePort('8444');setSlaveKey('demo-only')}
    if(modeDraft==='wg')setWgConfigPath('reserve.conf')
    if(modeDraft==='vless')setVlessLink('vless://demo.invalid')
    if(modeDraft==='hy2')setHy2Link('hy2://demo.invalid')
    if(modeDraft==='openvpn'){setOvpnPath('office.ovpn');setOvpnUser('demo-user');setOvpnPassword('demo-only')}
  }
  const rejectExample=async()=>{
    setBusy(true)
    try{await demoWarpFetch('/warper/settings/mode/'+modeDraft,{method:'POST',body:JSON.stringify({demoFail:true})})}
    catch(e){setRefusal(e.message)}
    finally{setBusy(false)}
  }`)
 .replace('className="wp-settings"','className="wp-settings" data-updating={updating}')
 .replace('onClick={() => setModeDraft(option.id)}','data-warp-mode={option.id} aria-pressed={selected} onClick={() => {setModeDraft(option.id);setRefusal("")}}')
 .replace('        <div className="mt-4 rounded-lg border bg-muted/10 p-4">\n          {modeDraft',`        <div className="wp-demo-actions">
          <span>Демо · используйте только тестовые данные</span>
          <Button size="sm" variant="outline" disabled={controlsDisabled} onClick={example}>Заполнить пример</Button>
          <Button size="sm" variant="outline" disabled={controlsDisabled} onClick={rejectExample}>Проверить отказ</Button>
        </div>
        {refusal&&<p role="alert" className="wp-refusal">{refusal} Режим на узле · {formatOutboundMode(currentMode)}</p>}
        <div className="mt-4 rounded-lg border bg-muted/10 p-4">
          {modeDraft`)
 .replace("return runAction(() => postWarperSingbox(action), messages[action], 'Ошибка sing-box')","return runAction(() => postWarperSingbox(action), messages[action], 'Ошибка sing-box').then(ok=>{if(ok)onUpdated?.();return ok})")
 .replace('нажмите «Выключить» вверху страницы.', 'нажмите «Выключить полностью» вверху страницы.')
 .replace('      const result = await action()', '      setRefusal("");const result = await action()')
 .replace('      success(result.message || okMessage)',`      if(okMessage.startsWith('Режим ')){
        setSlaveHost('');setSlaveKey('');setSlaveLink('');setSlavePort('8444');setVlessLink('');setHy2Link('');setOvpnUser('');setOvpnPassword('')
      }
      success(result.message || okMessage)`)
 .replace('Логин и пароль запоминаются для каждого .ovpn отдельно. Оставьте поля пустыми, чтобы\n                    использовать сохранённые.','Для демо используйте пример. Введённые логин и пароль не сохраняются.')
 .replace('onClick={() => void forgetOvpn()}',`onClick={()=>confirm({title:'Удалить сохранённый логин?',description:'Профиль '+ovpnPath+' на узле «'+activeNode?.name+'». Для следующего подключения может потребоваться повторный ввод данных.',confirmLabel:'Удалить логин',destructive:true,onConfirm:()=>forgetOvpn()})}`)
}
