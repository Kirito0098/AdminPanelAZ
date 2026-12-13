import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ShieldOff } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { PageLoadingFallback } from '@/components/LazyPage'
import { useFeatureModules } from '@/context/FeatureModulesContext'

interface FeatureGuardRouteProps {
  feature?: string
  anyOf?: string[]
  children: ReactNode
}

export default function FeatureGuardRoute({ feature, anyOf, children }: FeatureGuardRouteProps) {
  const { isEnabled, loading, refresh } = useFeatureModules()

  if (loading) {
    return (
      <PageLoadingFallback
        label="Проверка модулей"
        onRetry={() => {
          void refresh()
        }}
      />
    )
  }

  const allowed = anyOf?.length
    ? anyOf.some((key) => isEnabled(key))
    : feature
      ? isEnabled(feature)
      : true

  if (!allowed) {
    return (
      <Card className="mx-auto max-w-lg">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <ShieldOff size={18} />
            Раздел отключён
          </CardTitle>
          <CardDescription>Администратор отключил этот модуль в настройках панели.</CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild variant="secondary">
            <Link to="/">На главную</Link>
          </Button>
        </CardContent>
      </Card>
    )
  }

  return <>{children}</>
}
