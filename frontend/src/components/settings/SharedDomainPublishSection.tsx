import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { Switch } from '@/components/ui/switch'
import { Button } from '@/components/ui/button'

export function PublicationToggle({label, hint, value, change, disabled}: {
  label:string; hint:string; value:boolean; change:(value:boolean)=>void; disabled?:boolean
}) {
  return <div className="pd-toggle"><div><b>{label}</b><small>{hint}</small></div>
    <Switch aria-label={label} disabled={disabled} checked={value} onCheckedChange={change}/>
  </div>
}

export function PublicationReview({title, hint, changes, busy, onClose, apply}: {
  title:string; hint:string; changes:string[][]; busy:boolean; onClose:()=>void; apply:()=>void
}) {
  return <Dialog open onOpenChange={open => !open && !busy && onClose()}>
    <DialogContent className="pd-dialog" hideClose={busy}>
      <DialogTitle>{title}</DialogTitle><DialogDescription>{hint}</DialogDescription>
      {changes.map(([key,before,after]) => <div key={key} className="pd-line">
        <span>{key}</span><b>{before ? before+' → ' : ''}{after || '—'}</b>
      </div>)}
      <DialogFooter>
        <Button variant="outline" disabled={busy} onClick={onClose}>Отмена</Button>
        <Button disabled={busy} onClick={apply}>{busy ? 'Сохранение…' : 'Применить'}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
}
