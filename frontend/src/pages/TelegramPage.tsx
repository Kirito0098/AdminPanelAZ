import { Bell, Bot, Route, Send, Smartphone, WifiOff } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { Navigate } from 'react-router-dom'
import TelegramAlerts from '@/components/telegram/TelegramAlerts'
import TelegramDisableSection from '@/components/telegram/TelegramDisableSection'
import TelegramHero from '@/components/telegram/TelegramHero'
import TelegramOverviewCards from '@/components/telegram/TelegramOverviewCards'
import TelegramSettingsPanel from '@/components/telegram/TelegramSettingsPanel'
import { TELEGRAM_TAB_META } from '@/components/telegram/telegramLabels'
import { useTelegramSettings, type TelegramSection } from '@/components/telegram/useTelegramSettings'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import EmptyState from '@/components/ui/EmptyState'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useAuth } from '@/context/AuthContext'
import { usePageTab } from '@/hooks/usePageTab'

const TELEGRAM_TABS: Array<{ id: TelegramSection; icon: LucideIcon }> = [
  { id: 'bot', icon: Send },
  { id: 'miniapp', icon: Smartphone },
  { id: 'interactive', icon: Bot },
  { id: 'relay', icon: Route },
  { id: 'notify', icon: Bell },
]

const TAB_IDS = TELEGRAM_TABS.map((item) => item.id)

export default function TelegramPage() {
  const { user } = useAuth()
  // До хука настроек: обычный пользователь не должен получать отказы сервера на пути к главной.
  if (user?.role !== 'admin') return <Navigate to="/" replace />
  return <TelegramPageContent />
}

function TelegramPageContent() {
  // Неизвестное значение (в том числе старый алиас `?tab=auth`) даёт `bot`.
  const [tab, navigateTab] = usePageTab<TelegramSection>({ tabs: TAB_IDS, fallback: 'bot' })
  const tg = useTelegramSettings()

  const activeTabMeta = TELEGRAM_TAB_META[tab]

  // Ошибка загрузки не должна выглядеть как «Не настроен»: показываем причину и повтор.
  if (tg.loadError && !tg.settings) {
    return (
      <div className="space-y-5">
        <TelegramHero tg={tg} />
        <Card>
          <CardContent>
            <EmptyState
              icon={WifiOff}
              title="Настройки Telegram недоступны"
              description={tg.loadError}
              action={
                <Button onClick={() => void tg.load()} disabled={tg.loading}>
                  Повторить
                </Button>
              }
              className="py-10"
            />
          </CardContent>
        </Card>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      <TelegramHero tg={tg} />

      {tg.loadError && tg.settings && (
        <SettingsAlert variant="warning" title="Не удалось обновить настройки">
          <p>
            {tg.loadError} Показана последняя загруженная версия.{' '}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void tg.load()}
              disabled={tg.loading}
            >
              Повторить
            </Button>
          </p>
        </SettingsAlert>
      )}

      <TelegramOverviewCards tg={tg} loading={tg.loading} onNavigate={navigateTab} />

      <TelegramAlerts tg={tg} />

      <Tabs value={tab} onValueChange={(value) => navigateTab(value as TelegramSection)} className="space-y-4">
        <div className="space-y-2">
          <TabsList className="flex h-auto flex-wrap gap-1 bg-muted/50 p-1">
            {TELEGRAM_TABS.map((item) => {
              const meta = TELEGRAM_TAB_META[item.id]
              return (
                <TabsTrigger key={item.id} value={item.id} className="gap-1.5">
                  <item.icon size={14} />
                  <span className="hidden sm:inline">{meta.label}</span>
                  <span className="sm:hidden">{meta.shortLabel}</span>
                </TabsTrigger>
              )
            })}
          </TabsList>
          {activeTabMeta && (
            <p className="px-1 text-xs text-muted-foreground">{activeTabMeta.description}</p>
          )}
        </div>

        {TELEGRAM_TABS.map((item) => (
          <TabsContent key={item.id} value={item.id} className="mt-0">
            <TelegramSettingsPanel tg={tg} activeTab={item.id} onNavigate={navigateTab} />
          </TabsContent>
        ))}
      </Tabs>

      <TelegramDisableSection />
    </div>
  )
}
