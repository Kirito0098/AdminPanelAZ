import {
  Router,
  Monitor,
  Smartphone,
  Tablet,
  Laptop,
  Server,
  Tv,
  HardDrive,
  Box,
  Cable,
  type LucideIcon,
} from 'lucide-react'

type DeviceInfo = { device?: string | null; os?: string | null }
type Equipment = { device: string; os: string }

const devices: Record<string, [string, LucideIcon]> = {
  router: ['Роутер', Router],
  desktop: ['ПК', Monitor],
  laptop: ['Ноутбук', Laptop],
  phone: ['Телефон', Smartphone],
  tablet: ['Планшет', Tablet],
  server: ['Сервер', Server],
  tv: ['Телевизор', Tv],
  nas: ['NAS', HardDrive],
  other: ['Другое', Box],
}
const systems = [
  'Windows',
  'Linux',
  'macOS',
  'Android',
  'iOS',
  'iPadOS',
  'OpenWrt',
  'RouterOS',
  'KeeneticOS',
  'FreeBSD',
  'Android TV',
  'Другая',
]
export function DeviceIcon({
  config,
  fallback = Cable,
  size = 20,
}: {
  config: DeviceInfo
  fallback?: LucideIcon
  size?: number
}) {
  const Icon = devices[config.device ?? '']?.[1] ?? fallback
  return <Icon size={size} strokeWidth={1.75} aria-hidden />
}
export function deviceName(config: DeviceInfo) {
  return [devices[config.device ?? '']?.[0], config.os].filter(Boolean).join(' · ')
}
export function DeviceFields({
  value,
  change,
  disabled,
}: {
  value: Equipment
  change: (next: Equipment) => void
  disabled?: boolean
}) {
  const Icon = devices[value.device]?.[1] ?? Monitor
  return (
    <div className="rd-fields">
      <label>
        <span>Устройство</span>
        <div>
          <Icon size={17} aria-hidden />
          <select
            aria-label="Устройство"
            disabled={disabled}
            value={value.device}
            onChange={(e) => change({ ...value, device: e.target.value })}
          >
            <option value="">Не указано</option>
            {Object.entries(devices).map(([id, [label]]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </label>
      <label>
        <span>Операционная система</span>
        <select
          aria-label="Операционная система"
          disabled={disabled}
          value={value.os}
          onChange={(e) => change({ ...value, os: e.target.value })}
        >
          <option value="">Не указана</option>
          {systems.map((os) => (
            <option key={os}>{os}</option>
          ))}
        </select>
      </label>
    </div>
  )
}
