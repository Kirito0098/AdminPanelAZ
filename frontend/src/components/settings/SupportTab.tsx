import { ExternalLink, Heart, MessageSquare, Send, Star, User } from 'lucide-react'
import {
  SettingsCard,
  SettingsCardContent,
  SettingsCardDescription,
  SettingsCardHeader,
  SettingsCardTitle,
} from '@/components/settings/SettingsCard'
import { Button } from '@/components/ui/button'
import {
  AUTHOR_CONTACT_URL,
  DONATE_URL,
  FEEDBACK_URL,
  PRIVATE_GROUP_URL,
  REPO_URL,
} from '@/lib/docsUrls'

function ExternalButton({
  href,
  icon: Icon,
  children,
  variant = 'outline',
}: {
  href: string
  icon: typeof Star
  children: string
  variant?: 'default' | 'outline'
}) {
  return (
    <Button asChild variant={variant}>
      <a href={href} target="_blank" rel="noopener noreferrer">
        <Icon size={16} className="mr-2" />
        {children}
        <ExternalLink size={14} className="ml-2" />
      </a>
    </Button>
  )
}

export default function SupportTab() {
  return (
    <div className="space-y-4">
      <SettingsCard>
        <SettingsCardHeader>
          <SettingsCardTitle>Обратная связь</SettingsCardTitle>
          <SettingsCardDescription>
            Пожелания, баги и идеи — на доске AdminPanelAZ на Fider. Перед новой записью поищите
            похожие: если тема уже есть, проголосуйте за неё, а не создавайте дубликат. GitHub для
            этого не нужен.
          </SettingsCardDescription>
        </SettingsCardHeader>
        <SettingsCardContent>
          <ExternalButton href={FEEDBACK_URL} icon={MessageSquare} variant="default">
            Открыть доску на Fider
          </ExternalButton>
        </SettingsCardContent>
      </SettingsCard>

      <SettingsCard>
        <SettingsCardHeader>
          <SettingsCardTitle>Поддержка проекта</SettingsCardTitle>
          <SettingsCardDescription>
            Если панель вам помогает, поддержите проект: донат, закрытая группа в Telegram или личное
            сообщение автору. Сделано с любовью для сообщества AntiZapret.
          </SettingsCardDescription>
        </SettingsCardHeader>
        <SettingsCardContent className="flex flex-wrap gap-2">
          <ExternalButton href={DONATE_URL} icon={Heart}>
            Донат (CloudTips)
          </ExternalButton>
          <ExternalButton href={PRIVATE_GROUP_URL} icon={Send}>
            Приватная группа в Telegram
          </ExternalButton>
          <ExternalButton href={AUTHOR_CONTACT_URL} icon={User}>
            Личные сообщения
          </ExternalButton>
        </SettingsCardContent>
      </SettingsCard>

      <SettingsCard>
        <SettingsCardHeader>
          <SettingsCardTitle>Звезда на GitHub</SettingsCardTitle>
          <SettingsCardDescription>
            Понравился проект — поставьте ему звезду на GitHub. Это бесплатно, занимает секунду и
            помогает другим пользователям найти панель.
          </SettingsCardDescription>
        </SettingsCardHeader>
        <SettingsCardContent>
          <ExternalButton href={REPO_URL} icon={Star}>
            Поставить звезду
          </ExternalButton>
        </SettingsCardContent>
      </SettingsCard>
    </div>
  )
}
