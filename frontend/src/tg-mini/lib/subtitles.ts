import { pluralRu } from '@/lib/plural'

export function configsSubtitle(nodeCount: number, groupCount: number): string {
  const names = pluralRu(groupCount, ['имени', 'именах', 'именах'])
  return `${nodeCount} ${pluralRu(nodeCount, ['конфиг', 'конфига', 'конфигов'])} на ${groupCount} ${names}`
}

export function adminConfigsSubtitle(count: number): string {
  return `${count} ${pluralRu(count, ['конфиг', 'конфига', 'конфигов'])} на активном сервере`
}

export function clientsSubtitle(count: number): string {
  return `${count} ${pluralRu(count, ['абонент', 'абонента', 'абонентов'])}`
}

export function threadsSubtitle(count: number): string {
  return `${count} ${pluralRu(count, ['диалог', 'диалога', 'диалогов'])}`
}

export function requestsSubtitle(total: number, shown: number): string {
  if (shown < total) {
    return `${total} ${pluralRu(total, ['ожидает', 'ожидают', 'ожидают'])} решения · показаны первые ${shown}`
  }
  return `${total} ${pluralRu(total, ['ожидает', 'ожидают', 'ожидают'])} решения`
}

export function unlockCodesSubtitle(count: number): string {
  return `${count} ${pluralRu(count, ['unlock-ключ', 'unlock-ключа', 'unlock-ключей'])}`
}
