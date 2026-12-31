import { Navigate } from 'react-router-dom'
import AntizapretConfigTab from '@/components/protocols/antizapret/AntizapretConfigTab'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useAuth } from '@/context/AuthContext'

export default function AntizapretConfigPage() {
  const { isEnabled } = useFeatureModules()
  const { user } = useAuth()

  if (user?.role !== 'admin') {
    return <Navigate to="/routing" replace />
  }

  return (
    <AntizapretConfigTab
      showDns={isEnabled('openvpn')}
      showRouting={isEnabled('routing')}
      showWarper={isEnabled('warper')}
    />
  )
}
