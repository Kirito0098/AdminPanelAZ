import type { User } from '@/types'

export default function SubscriberAvatar({ user }: { user: User }) {
  return (
    <span className="ru-avatar" data-hue={user.id % 5}>
      <span aria-hidden>{user.username.slice(0, 2).toUpperCase()}</span>
      {user.online && (
        <i title="Онлайн">
          <span className="sr-only">Онлайн</span>
        </i>
      )}
    </span>
  )
}
