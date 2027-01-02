import type { EditFileEntry } from '@/types'
import type { EditFileTransferResult } from '@/api/client'
import type { LucideIcon } from 'lucide-react'
interface CatalogProps {
  files: EditFileEntry[]
  labels: Record<string, string>
  meta: (key: string) => { group: string; icon: LucideIcon }
}
import { useEffect, useRef, useState, useMemo } from 'react'
import { Search, ChevronDown, ChevronUp, FolderOpen, FileText, Copy, Check } from 'lucide-react'

import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Settings2, EyeOff } from 'lucide-react'

const visibilityKey = (id: number) => 'relay:editor:hidden:v1:' + id
const sessionChoices = new Map<number, string[]>()
export function readHidden(id?: number): string[] {
  if (id == null) return []
  const choice = sessionChoices.get(id)
  if (choice) return choice
  try {
    const keys = JSON.parse(window.localStorage.getItem(visibilityKey(id)) || '[]')
    return Array.isArray(keys) ? keys.filter((k) => typeof k === 'string') : []
  } catch {
    return []
  }
}
function Visibility({
  files,
  labels,
  meta,
  initial,
  close,
  apply,
}: CatalogProps & { initial: string[]; close: () => void; apply: (keys: string[]) => void }) {
  const [excluded, setExcluded] = useState(initial)
  const count = files.filter((f) => !excluded.includes(f.key)).length
  function toggle(rows: EditFileEntry[], visible: boolean) {
    const keys = new Set(rows.map((f) => f.key))
    setExcluded((prev) => (visible ? prev.filter((k) => !keys.has(k)) : [...new Set([...prev, ...keys])]))
  }
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <DialogContent className="fe-options">
        <header>
          <DialogTitle>Видимость файлов</DialogTitle>
          <DialogDescription>
            Отметьте файлы для списка на всех узлах. Скрытые файлы доступны через поиск и входят в «Все файлы» при
            копировании.
          </DialogDescription>
        </header>
        <div className="fe-choice-bar">
          <span aria-live="polite">
            Видно {count} из {files.length}
          </span>
          <button type="button" disabled={count === files.length} onClick={() => setExcluded([])}>
            Показать все
          </button>
        </div>
        <div className="fe-choices">
          {Object.entries(labels).map(([group, title]) => {
            const rows = files.filter((f) => meta(f.key).group === group)
            if (!rows.length) return null
            const on = rows.filter((f) => !excluded.includes(f.key)).length
            return (
              <section key={group}>
                <label>
                  <Checkbox
                    aria-label={'Группа ' + title}
                    checked={on === 0 ? false : on === rows.length ? true : 'indeterminate'}
                    onCheckedChange={(v) => toggle(rows, v === true)}
                  />
                  {title}
                  <small>
                    {on}/{rows.length}
                  </small>
                </label>
                {rows.map((f) => (
                  <label key={f.key} title={f.filename}>
                    <Checkbox
                      aria-label={f.title}
                      checked={!excluded.includes(f.key)}
                      onCheckedChange={(v) => toggle([f], v === true)}
                    />
                    <span>{f.title}</span>
                    <code>{f.filename}</code>
                  </label>
                ))}
              </section>
            )
          })}
        </div>
        <footer>
          {!count && <small role="alert">Оставьте хотя бы один файл.</small>}
          <Button variant="outline" type="button" onClick={close}>
            Отмена
          </Button>
          <Button type="button" disabled={!count} onClick={() => apply(excluded)}>
            Применить
          </Button>
        </footer>
      </DialogContent>
    </Dialog>
  )
}

export function FileList({
  files,
  labels,
  meta,
  active,
  select,
  dirty,
  userId,
}: CatalogProps & { active: string | null; dirty: boolean; select: (key: string) => void; userId?: number }) {
  const [excluded, change] = useState(() => readHidden(userId))
  const [settings, configure] = useState(false)
  const [temporary, warn] = useState(false)
  const visible = files.filter((f) => !excluded.includes(f.key))
  function apply(keys: string[]) {
    change(keys)
    configure(false)
    if (userId == null) {
      warn(true)
      return
    }
    try {
      if (keys.length) window.localStorage.setItem(visibilityKey(userId), JSON.stringify(keys))
      else window.localStorage.removeItem(visibilityKey(userId))
      sessionChoices.delete(userId)
      warn(false)
    } catch {
      sessionChoices.set(userId, keys)
      warn(true)
    }
  }
  const settingsButton = (
    <button
      type="button"
      className="fe-settings"
      title="Видимость файлов"
      aria-label="Видимость файлов"
      onClick={() => configure(true)}
    >
      <Settings2 size={17} />
    </button>
  )

  const [query, search] = useState(''),
    [mobile, expand] = useState(false)
  const [hidden, hide] = useState<Record<string, boolean>>({ adblock: true, warp: true, dns: true })
  const current = files.find((f) => f.key === active)
  const q = query.trim().toLowerCase()
  const found = (q ? files : visible).filter((f) =>
    [f.filename, f.title, labels[meta(f.key).group]].join(' ').toLowerCase().includes(q),
  )
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!active) return
    const group = meta(active).group
    hide((prev) => ({ ...prev, [group]: false }))
  }, [active, meta])
  useEffect(() => {
    const root = list.current,
      el = root?.querySelector('[aria-current=true]')
    if (el && root && !q) {
      const a = el.getBoundingClientRect(),
        b = root.getBoundingClientRect()
      if (a.bottom > b.bottom || a.top < b.top) root.scrollTop += a.top - b.top - 40
    }
  }, [active, q, mobile, hidden])
  return (
    <aside className="fe-list" data-open={mobile}>
      <div className="fe-mobile">
        <button className="fe-picker" aria-expanded={mobile} onClick={() => expand(!mobile)}>
          <FolderOpen size={16} />
          <span>{current?.title || 'Выберите файл'}</span>
          <ChevronDown size={16} />
        </button>
        {settingsButton}
      </div>
      <div className="fe-catalog">
        <div className="fe-caption">
          <FolderOpen size={16} />
          Файлы <small>{visible.length === files.length ? files.length : visible.length + ' из ' + files.length}</small>
          {settingsButton}
        </div>
        <label className="fe-search">
          <Search size={15} />
          <input
            aria-label="Поиск файлов"
            type="search"
            placeholder="Название или имя файла"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        {temporary && <small role="status">Выбор сохранён до перезагрузки</small>}
        {active && excluded.includes(active) && (
          <button className="fe-restore" onClick={() => apply(excluded.filter((k) => k !== active))}>
            <EyeOff size={14} />
            Вернуть открытый файл в список
          </button>
        )}
        <div className="fe-scroll" ref={list}>
          {!found.length && <p>Нет совпадений</p>}
          {Object.entries(labels).map(([key, title]) => {
            const rows = found.filter((f) => meta(f.key).group === key)
            if (!rows.length) return null
            const open = !!q || !hidden[key]
            return (
              <div key={key}>
                <button
                  className="fe-category"
                  disabled={!!q}
                  aria-expanded={open}
                  onClick={() => hide({ ...hidden, [key]: open })}
                >
                  <ChevronDown size={14} />
                  {title}
                  <small>{rows.length}</small>
                </button>
                {open &&
                  rows.map((f) => {
                    const Icon = meta(f.key).icon || FileText
                    return (
                      <button
                        className="fe-item"
                        key={f.key}
                        aria-current={f.key === active}
                        title={f.filename}
                        onClick={() => {
                          select(f.key)
                          expand(false)
                          search('')
                        }}
                      >
                        <Icon size={15} />
                        <span>{f.title}</span>
                        {excluded.includes(f.key) && <EyeOff size={14} aria-label="Скрыт из списка" />}
                        {dirty && f.key === active && <i aria-label="Несохранённые изменения" />}
                      </button>
                    )
                  })}
              </div>
            )
          })}
        </div>
      </div>
      {settings && (
        <Visibility
          files={files}
          meta={meta}
          labels={labels}
          initial={excluded}
          close={() => configure(false)}
          apply={apply}
        />
      )}
    </aside>
  )
}

export function TextDesk({
  value,
  onChange,
  readOnly,
  title,
  placeholder,
  stats,
  save,
}: {
  value: string
  onChange: (text: string) => void
  readOnly: boolean
  title?: string
  placeholder?: string
  stats: string
  save: () => void
}) {
  const input = useRef<HTMLTextAreaElement>(null),
    gutter = useRef<HTMLDivElement>(null),
    find = useRef<HTMLInputElement>(null)
  const [term, search] = useState(''),
    [index, move] = useState(-1),
    [line, locate] = useState(1),
    [copied, mark] = useState(false)
  const lines = useMemo(() => value.split('\n'), [value])
  const matches = useMemo(() => {
    if (!term) return []
    const hits: number[] = [],
      needle = term.toLowerCase(),
      text = value.toLowerCase()
    for (let at = text.indexOf(needle); at >= 0; at = text.indexOf(needle, at + needle.length)) hits.push(at)
    return hits
  }, [value, term])
  function jump(delta: number) {
    if (!matches.length) return
    const i = index < 0 ? (delta < 0 ? matches.length - 1 : 0) : (index + delta + matches.length) % matches.length,
      at = matches[i],
      el = input.current
    if (!el) return
    move(i)
    el.focus()
    el.setSelectionRange(at, at + term.length)
    el.scrollTop = Math.max(0, (value.slice(0, at).split('\n').length - 1) * 24 - el.clientHeight / 2)
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      mark(true)
      setTimeout(() => mark(false), 1400)
    } catch {
      input.current?.focus()
      input.current?.select()
    }
  }
  return (
    <div
      className="fe-sheet"
      onKeyDown={(e) => {
        if (e.ctrlKey || e.metaKey) {
          if (e.key.toLowerCase() === 'f') {
            e.preventDefault()
            find.current?.focus()
            find.current?.select()
          }
          if (e.key.toLowerCase() === 's') {
            e.preventDefault()
            if (!readOnly) save()
          }
        }
        if (e.key === 'F3') {
          e.preventDefault()
          jump(e.shiftKey ? -1 : 1)
        }
      }}
    >
      <div className="fe-tools">
        <label className="fe-search">
          <Search size={15} />
          <input
            type="search"
            ref={find}
            value={term}
            aria-label="Поиск в файле"
            placeholder="Поиск в файле"
            onChange={(e) => {
              search(e.target.value)
              move(-1)
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                jump(e.shiftKey ? -1 : 1)
              }
            }}
          />
        </label>
        {term ? (
          <>
            <small>{matches.length ? Math.max(0, index + 1) + ' / ' + matches.length : 'Не найдено'}</small>
            <button aria-label="Предыдущее совпадение" disabled={!matches.length} onClick={() => jump(-1)}>
              <ChevronUp />
            </button>
            <button aria-label="Следующее совпадение" disabled={!matches.length} onClick={() => jump(1)}>
              <ChevronDown />
            </button>
          </>
        ) : (
          <small>{stats}</small>
        )}
        <button aria-label="Копировать содержимое" title="Копировать содержимое" onClick={copy}>
          {copied ? <Check /> : <Copy />}
        </button>
      </div>
      <div className="fe-code">
        <div ref={gutter} aria-hidden>
          {lines.length < 3000
            ? lines.map((_, i) => (
                <span data-current={line === i + 1} key={i}>
                  {i + 1}
                </span>
              ))
            : lines.map((_, i) => i + 1).join('\n')}
        </div>
        <textarea
          wrap="off"
          ref={input}
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          aria-label={'Содержимое списка «' + title + '»'}
          value={value}
          onChange={(e) => {
            onChange(e.target.value)
            move(-1)
          }}
          readOnly={readOnly}
          placeholder={placeholder}
          onScroll={(e) => {
            if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop
          }}
          onSelect={(e) => locate(value.slice(0, e.currentTarget.selectionStart).split('\n').length)}
        />
      </div>
    </div>
  )
}
export function TransferSummary({ result, sourceLabel }: { result: EditFileTransferResult; sourceLabel?: string }) {
  return (
    <div className="fe-results">
      <h3>{result.message}</h3>
      <p>
        Источник · {sourceLabel || result.source_node_name} · Выбрано файлов · {result.files.length}
      </p>
      <div className="fe-totals">
        <span>
          Успешно <b>{result.nodes_success}</b>
        </span>
        <span>
          Ошибки <b>{result.nodes_failed}</b>
        </span>
        <span>
          Пропущено <b>{result.nodes_skipped}</b>
        </span>
      </div>
      {result.per_node.map((r) => (
        <section key={r.node_id}>
          <div>
            <b>{r.node_name || 'Узел ' + r.node_id}</b>
            <span data-state={r.status}>{{ success: 'Готово', failed: 'Ошибка', skipped: 'Пропущено' }[r.status]}</span>
          </div>
          <small>
            {result.verified
              ? r.transferred_files?.length
                ? `Проверено файлов · ${r.transferred_files.length}`
                : r.status === 'skipped' ? 'Файлы не записывались' : 'Нет подтверждённых записей'
              : `Записано файлов · ${r.transferred_files?.length ?? 0}`}
          </small>
          {!!r.unsupported_files?.length && <p>Не поддерживаются: {r.unsupported_files.join(', ')}</p>}
          {r.error && <p>{r.error}</p>}
          {r.failed?.map((f) => (
            <p key={f.file}>
              {f.file} · {f.error}
            </p>
          ))}
          {r.doall_output && <p>{r.doall_output}</p>}
        </section>
      ))}
    </div>
  )
}
