import { ArrowDown, ArrowUp } from 'lucide-react'
import { Label } from '@/components/ui/label'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'

export type MinDurationFilter = 'any' | '15m' | '1h' | '4h'
export type NocSortKey = 'client' | 'traffic' | 'time' | 'rate' | 'duration'
export type NocSortDir = 'asc' | 'desc'

/** Один словарь сортировки для селекта и заголовков таблицы подключений. */
export const NOC_SORT_LABELS: Record<NocSortKey, string> = {
  client: 'Имя клиента',
  traffic: 'Трафик',
  rate: 'Скорость',
  duration: 'Длительность',
  time: 'Последняя активность',
}

type NocConnectionFiltersProps = {
  showNodeFilter: boolean
  filterNode: string
  filterCity: string
  filterIsp: string
  minDuration: MinDurationFilter
  sortKey: NocSortKey
  sortDir: NocSortDir
  nodeOptions: string[]
  cityOptions: string[]
  ispOptions: string[]
  onFilterNode: (v: string) => void
  onFilterCity: (v: string) => void
  onFilterIsp: (v: string) => void
  onMinDuration: (v: MinDurationFilter) => void
  onSortKey: (v: NocSortKey) => void
  onSortDirChange: (v: NocSortDir) => void
  className?: string
}

const ALL = '__all__'
const NONE = '__none__'

export default function NocConnectionFilters({
  showNodeFilter,
  filterNode,
  filterCity,
  filterIsp,
  minDuration,
  sortKey,
  sortDir,
  nodeOptions,
  cityOptions,
  ispOptions,
  onFilterNode,
  onFilterCity,
  onFilterIsp,
  onMinDuration,
  onSortKey,
  onSortDirChange,
  className,
}: NocConnectionFiltersProps) {
  return (
    <div
      className={cn(
        'grid grid-cols-2 gap-3 sm:flex sm:flex-wrap',
        className,
      )}
    >
      {showNodeFilter && (
        <div className="min-w-[140px] space-y-1">
          <Label className="text-[11px] text-muted-foreground">Узел</Label>
          <Select value={filterNode || ALL} onValueChange={(v) => onFilterNode(v === ALL ? '' : v)}>
            <SelectTrigger aria-label="Узел" className="h-8 text-xs max-md:min-h-[44px]">
              <SelectValue placeholder="Все" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>Все</SelectItem>
              {nodeOptions.map((name) => (
                <SelectItem key={name} value={name}>
                  {name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
      <div className="min-w-[140px] space-y-1">
        <Label className="text-[11px] text-muted-foreground">Город</Label>
        <Select value={filterCity || ALL} onValueChange={(v) => onFilterCity(v === ALL ? '' : v)}>
          <SelectTrigger aria-label="Город" className="h-8 text-xs max-md:min-h-[44px]">
            <SelectValue placeholder="Все" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Все</SelectItem>
            <SelectItem value={NONE}>без гео</SelectItem>
            {cityOptions.map((name) => (
              <SelectItem key={name} value={name}>
                {name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="min-w-[140px] space-y-1">
        <Label className="text-[11px] text-muted-foreground">Провайдер</Label>
        <Select value={filterIsp || ALL} onValueChange={(v) => onFilterIsp(v === ALL ? '' : v)}>
          <SelectTrigger aria-label="Провайдер" className="h-8 text-xs max-md:min-h-[44px]">
            <SelectValue placeholder="Все" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Все</SelectItem>
            <SelectItem value={NONE}>без провайдера</SelectItem>
            {ispOptions.map((name) => (
              <SelectItem key={name} value={name}>
                {name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="min-w-[120px] space-y-1">
        <Label className="text-[11px] text-muted-foreground">Длительность</Label>
        <Select value={minDuration} onValueChange={(v) => onMinDuration(v as MinDurationFilter)}>
          <SelectTrigger aria-label="Длительность" className="h-8 text-xs max-md:min-h-[44px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="any">любая</SelectItem>
            <SelectItem value="15m">&gt;15м</SelectItem>
            <SelectItem value="1h">&gt;1ч</SelectItem>
            <SelectItem value="4h">&gt;4ч</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div className="min-w-[180px] space-y-1">
        <Label className="text-[11px] text-muted-foreground">Сортировка</Label>
        <div className="flex gap-1">
          <Select value={sortKey} onValueChange={(v) => onSortKey(v as NocSortKey)}>
            <SelectTrigger aria-label="Сортировка" className="h-8 flex-1 text-xs max-md:min-h-[44px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="traffic">{NOC_SORT_LABELS.traffic}</SelectItem>
              <SelectItem value="rate">{NOC_SORT_LABELS.rate}</SelectItem>
              <SelectItem value="duration">{NOC_SORT_LABELS.duration}</SelectItem>
              <SelectItem value="time">{NOC_SORT_LABELS.time}</SelectItem>
              <SelectItem value="client">{NOC_SORT_LABELS.client}</SelectItem>
            </SelectContent>
          </Select>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 shrink-0 px-2 max-md:min-h-[44px]"
            aria-label={sortDir === 'asc' ? 'Сортировать по убыванию' : 'Сортировать по возрастанию'}
            title={sortDir === 'asc' ? 'Сортировать по убыванию' : 'Сортировать по возрастанию'}
            onClick={() => onSortDirChange(sortDir === 'asc' ? 'desc' : 'asc')}
          >
            {sortDir === 'asc' ? <ArrowUp size={14} /> : <ArrowDown size={14} />}
          </Button>
        </div>
      </div>
    </div>
  )
}

export const NOC_FILTER_NONE = NONE

export function minDurationSeconds(filter: MinDurationFilter): number | null {
  if (filter === '15m') return 15 * 60
  if (filter === '1h') return 3600
  if (filter === '4h') return 4 * 3600
  return null
}
