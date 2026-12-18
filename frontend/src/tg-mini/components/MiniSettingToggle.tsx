import { Switch } from '@/components/ui/switch'

interface MiniSettingToggleProps {
  label: string
  checked: boolean
  onCheckedChange: (checked: boolean) => void
}

export default function MiniSettingToggle({
  label,
  checked,
  onCheckedChange,
}: MiniSettingToggleProps) {
  return (
    <div className="tg-mini-setting-row">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium leading-snug">{label}</p>
      </div>
      <Switch checked={checked} onCheckedChange={onCheckedChange} aria-label={label} />
    </div>
  )
}
