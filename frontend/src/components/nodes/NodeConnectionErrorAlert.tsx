import SettingsAlert from '@/components/settings/SettingsAlert'
import DocsLink from '@/components/shared/DocsLink'
import { DOCS } from '@/lib/docsUrls'
import type { Node } from '@/types'
import { isProxyNode } from './nodeKind'
import { isWrongVersionSslError, nodeTransportId } from './nodeHelpers'

export default function NodeConnectionErrorAlert({
  node,
  lastError,
}: {
  node: Node
  lastError: string
}) {
  const isProxy = isProxyNode(node)
  const transport = nodeTransportId(node)
  if (isWrongVersionSslError(lastError)) {
    return (
      <SettingsAlert variant="warning" title="Несовпадение протокола (SSL)">
        {transport === 'ssh' ? (
          <>
            Панель подключается к SSH-туннелю по HTTPS, а узел отвечает по HTTP (или наоборот).
            Проверьте настройки туннеля и порт sshd на узле, ключ панели и подъём туннеля —
            mTLS тут ни при чём. <DocsLink href={DOCS.nodeSsh} label="Инструкция SSH-туннеля" />
          </>
        ) : transport === 'mtls' ? (
          <>
            Панель подключается по HTTPS, а узел отвечает по HTTP: на нём выключен mTLS или его переустановили.
            Переключите способ связи на <strong>HTTP</strong>, затем снова на <strong>HTTPS + mTLS</strong> — панель
            выдаст узлу новые сертификаты.
          </>
        ) : isProxy ? (
          <>
            Узел отвечает по HTTPS (mTLS), а панель — по HTTP. Нажмите{' '}
            <strong>«Отметить mTLS»</strong> в меню узла после ручной настройки сертификатов
            proxy_agent. <DocsLink href={DOCS.proxyAgent} label="Инструкция proxy_agent" />
          </>
        ) : (
          <>
            Узел отвечает по HTTPS (mTLS), а панель — по HTTP. Нажмите{' '}
            <strong>«Включить mTLS»</strong> в меню узла или отключите mTLS на node agent.
          </>
        )}
      </SettingsAlert>
    )
  }
  return (
    <SettingsAlert variant="danger" title="Ошибка связи">
      {lastError}
    </SettingsAlert>
  )
}
